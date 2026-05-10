"""Networking machinery for the Walytis Blockchain (except joining)."""

import json
import os
import time
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from random import randint
from threading import Lock

from ipfs_tk_generics.client import IpfsClient
from ipfs_tk_peer_monitor import PeerMonitor

from .scheduler import get_scheduler

if True:
    # pylint: disable=import-error
    from brenthy_tools_beta.utils import bytes_to_string, string_to_bytes

    from walytis_beta_tools._experimental.ipfs_interface import ipfs

    # walytis_beta_tools must be loaded only after IPFS is initialised
    from walytis_beta_tools.block_model import (
        decode_long_id,
        decode_short_id,
        is_block_id_long,
        short_from_long_id,
    )
    from walytis_beta_tools.log import logger_networking as logger

STARTUP_BLOCKLISTENER_PATIENCE = 10  # seconds
RUNTIME_BLOCKLISTENER_PATIENCE = 20  # seconds
PM_FILE_WRITE_INTERVALL_SEC = 20
# estimation of the latency in block-message composition, pubsub-transmission
# and reception-processing  (prefer overestimate, NON-ZERO)
estimated_pubsub_latency_sec = 10  # TODO: measure pubsub latency

# at what intervall should we check the number of pubsub-connected peers
PUBSUB_PEERS_CHECK_INTERVALL_S = 100
IPFS_PIN_CACHE_AGE_SEC = 300
IPFS_PIN_RENEWAL_PERIOD_SEC = IPFS_PIN_CACHE_AGE_SEC - 150


class Networking(ABC):
    """The Walytis blockchain's networking machinery."""

    lastcoms_time = datetime.now(timezone.utc)
    pubsub_topic = ""
    # variable for keeping track of the newest of LatestBlockRequests replies
    __shared_leaf_blocks: dict[str, datetime] = {}
    __lslb_lock = (
        Lock()
    )  # lock to regulate access to self.__shared_leaf_blocks

    # defined in class Blockchain:
    blockchain_id: str
    name: str
    current_endblocks: list[bytearray]
    _terminate: bool

    # defined in walytis_beta_appdata
    ipfs_peers_path = ""
    ipfs: IpfsClient

    def __init__(self):
        """Initialise core networking machinery."""
        try:
            self.peer_monitor = PeerMonitor(ipfs, self.ipfs_peers_path)
        except json.decoder.JSONDecodeError:
            os.remove(self.ipfs_peers_path)
            self.peer_monitor = PeerMonitor(ipfs, self.ipfs_peers_path)
        self.peer_monitor.file_write_interval_sec = PM_FILE_WRITE_INTERVALL_SEC
        # initialise pubsub peer count tracking
        self._pubsub_peers: list[str] = []
        self._last_pubsub_peers_check = datetime.now(timezone.utc) - timedelta(
            seconds=PUBSUB_PEERS_CHECK_INTERVALL_S + 1
        )
        self.ipfs_peer_id = ipfs.peer_id
        get_scheduler().add_task(
            f"{self.name} - Leaf-Blocks-Broadcaster",
            self.leaf_blocks_broadcaster,
            (STARTUP_BLOCKLISTENER_PATIENCE,),
            delay_sec=STARTUP_BLOCKLISTENER_PATIENCE,
        )

    def listen_for_blocks(self) -> None:
        """Start listening for new blocks on this blockchain."""
        self.check_alive()  # ensure this Blockchain object isn't shutting down

        self.pubsub_listener = ipfs.pubsub.subscribe(
            self.blockchain_id, self.pubsub_message_handler
        )
        # logger.debug(f"Created PubSub listener for {self.name[:10]}")

    def pubsub_message_handler(self, pubsub_packet: dict) -> None:
        """Handle a pubsub message on the channel for new blocks comms."""
        self.check_alive()  # ensure this Blockchain object isn't shutting down

        if self._terminate:
            return

        try:
            data = json.loads(pubsub_packet["data"].decode())
            sender_id = pubsub_packet["senderID"]
        except Exception as e:
            logger.error(e)
            raise TypeError(
                f"Pubsub message handler received unexpected type "
                f"{type(pubsub_packet)}"
            )
        message: str = data["message"]
        if not sender_id == self.ipfs_peer_id:
            self.peer_monitor.register_contact_event(sender_id)
        if message == "New block!":
            self.lastcoms_time = datetime.now(timezone.utc)
            self.update_shared_leaf_blocks([data["block_id"]])
            block_id = string_to_bytes(data["block_id"])
            if not block_id:
                raise Exception("Pubsub Message Handler: Empty block ID")
            if not self.is_block_known(block_id):
                logger.debug(
                    f"{self.name[:10]}: PubSub: Received data for new block :"
                    f"{decode_short_id(block_id)['topics']}"
                )
                self.new_block_published(block_id)

        elif message == "Leaf blocks:":
            # logger.debug(
            #     "PubSub: Received leaf blocks broadcast on "
            #     f"{self.name[:10]}."
            # )
            self.lastcoms_time = datetime.now(timezone.utc)
            # leaf_blocks = [
            #     string_to_bytes(block_id) for block_id in data["leaf_blocks"]
            # ]
            leaf_blocks = data["leaf_blocks"]
            self.update_shared_leaf_blocks(leaf_blocks)
            for block_id_str in leaf_blocks:
                block_id = string_to_bytes(block_id_str)
                # download and process block if we don't know it yet
                if not self.is_block_known(block_id):
                    logger.debug(
                        f"{self.name[:10]}: "
                        "PubSub: Leaf block: "
                        f"{decode_short_id(block_id)['topics']}"
                    )
                    self.new_block_published(block_id)

            return

    def update_shared_leaf_blocks(
        self, leaf_blocks: list[str], already_locked: bool = False
    ) -> None:
        """Add the provided block IDs to our list of shared leaf-blocks."""
        now = datetime.now(timezone.utc)
        if not already_locked:
            self.__lslb_lock.acquire()
        # update list with newly broadcast blocks
        for block_id_str in leaf_blocks:
            if block_id_str in self.__shared_leaf_blocks.keys():
                self.__shared_leaf_blocks[block_id_str] = now
            else:
                self.__shared_leaf_blocks.update({block_id_str: now})

        # remove older entries in list
        for block_id_str in list(self.__shared_leaf_blocks.keys()):
            entry_age = (
                now - self.__shared_leaf_blocks[block_id_str]
            ).total_seconds()
            if entry_age > RUNTIME_BLOCKLISTENER_PATIENCE:
                self.__shared_leaf_blocks.pop(block_id_str)

        if not already_locked:
            self.__lslb_lock.release()

    def check_and_publish_leaf_blocks(self) -> None:
        """Publish a latestblock message if the last message's were older.

        A broadcast is suppressed when each of our local leaf blocks is
        either present directly in the recent shared-leaf-blocks gossip,
        or appears as a parent of a long-ID gossip entry (i.e. a peer has
        already broadcast a child of our leaf, so the leaf is implicitly
        known to the swarm). Decoding gossip entries to extract parents
        only happens on the missing path, to keep the steady state cheap.
        """
        # (long_id_str, short_id_str) for each of our local leaf blocks
        leaf_pairs = [
            (
                bytes_to_string(block_id),
                bytes_to_string(short_from_long_id(block_id)),
            )
            for block_id in self.current_endblocks
        ]

        # if this blockchain is up and running properly yet, exit
        if not leaf_pairs:
            return

        self.__lslb_lock.acquire()

        # clean up outdated entries
        self.update_shared_leaf_blocks([], already_locked=True)

        # Local leaves not directly present in the recent gossip.
        missing = [
            pair
            for pair in leaf_pairs
            if pair[0] not in self.__shared_leaf_blocks
        ]

        # Only pay the decode cost when something looks missing.
        if missing:
            covered_parents: set[str] = set()
            for shared_id_str in self.__shared_leaf_blocks.keys():
                shared_id = string_to_bytes(shared_id_str)
                if not is_block_id_long(shared_id):
                    continue  # short-ID legacy entry: no parents to extract
                try:
                    parents = decode_long_id(shared_id)["parents"]
                except Exception as e:
                    logger.error(e)
                    continue
                for parent in parents:
                    covered_parents.add(bytes_to_string(parent))

            # Our leaves' short-ID strings vs gossip parents (also short IDs).
            missing = [
                pair for pair in missing if pair[1] not in covered_parents
            ]

        if missing:
            leaf_blocks = [pair[0] for pair in leaf_pairs]
            data = json.dumps(
                {"message": "Leaf blocks:", "leaf_blocks": leaf_blocks}
            ).encode()
            try:
                # logger.debug(f"{self.name[:10]}: Pubsub: Broadcasting...")
                ipfs.pubsub.publish(self.blockchain_id, data)
            except Exception as e:
                logger.error(e)
        self.update_shared_leaf_blocks(
            [pair[0] for pair in leaf_pairs], already_locked=True
        )
        self.__lslb_lock.release()

    def leaf_blocks_broadcaster(self, waiting_duration: float) -> None:
        """Broadcast our leaf blocks whenever the pubsub channel gets quiet.

        Self-reschedules with a fresh jittered delay so that peers do not
        broadcast in lockstep.
        """
        if self._terminate:
            return

        # logger.debug("SCH: leaf_blocks_broadcaster")
        time_since_last_coms = None
        if self.lastcoms_time:
            time_since_last_coms = (
                datetime.now(timezone.utc) - self.lastcoms_time
            ).total_seconds()

        self.check_and_publish_leaf_blocks()

        # generate wait tim ebefore reexcuting, with jitter
        next_delay = (
            RUNTIME_BLOCKLISTENER_PATIENCE + self.network_random_duration()
        )
        try:
            get_scheduler().add_task(
                f"{self.name} - Leaf-Blocks-Broadcaster",
                self.leaf_blocks_broadcaster,
                (next_delay,),
                delay_sec=next_delay,
            )
        except RuntimeError:
            pass

    def get_pubsub_peers(self) -> list[str]:
        """Get a list of IPFS peers currently listing on our pubsub channel."""
        if (
            datetime.now(timezone.utc) - self._last_pubsub_peers_check
        ).total_seconds() > PUBSUB_PEERS_CHECK_INTERVALL_S:
            self._pubsub_peers = ipfs.pubsub.list_peers(self.blockchain_id)
            self._last_pubsub_peers_check = datetime.now(timezone.utc)
        return self._pubsub_peers

    def network_random_duration(self) -> int:
        """Get random waiting duration for simultaneous broadacast avoidance.

        Use this to prevent all nodes from broadcasting at once.
        The duration is proportional to the number of connected Walytis nodes
        and the estimated network latency.
        """
        # the number of Brenthy nodes we are connected to on pubsub
        return randint(
            0, len(self.get_pubsub_peers()) * estimated_pubsub_latency_sec
        )

    def wait_seconds(self, seconds: int) -> bool:
        """Wait for the given duration, breaking if we're shutting down.

        Args:
            seconds (int): duration to wait for
        Returns:
            bool: whether or not this blockchain is still running
        """
        for i in range(round(seconds * 100)):
            if self._terminate:
                return False
            time.sleep(0.01)
        if self._terminate:
            return False
        return True

    def get_peers(self) -> list[str]:
        """Get IPFS peer IDs of nodes who are currently online."""
        # get peers who are currently online
        pubsub_peers = self.get_pubsub_peers()

        # get peer IDs and date of last contact of peers from whome we have
        # received messages from recently who are currently online
        contacted_peers = [
            (peer.peer_id(), peer.last_seen() or datetime.now(timezone.utc))
            for peer in self.peer_monitor.peers()
            if peer.peer_id() in pubsub_peers
        ]
        # sort by date, newest first
        contacted_peers.sort(key=lambda x: x[1], reverse=True)

        peers = [peer_id for peer_id, last_seen in contacted_peers]

        # get peers we are connected to on the pubsub channel
        # from whom we haven't heard any messages yet
        for peer in pubsub_peers:
            if peer not in peers:
                peers.append(peer)
        return peers

    @abstractmethod  # defined in BlockRecords
    def is_block_known(self, block_id: bytearray) -> bool:
        """Check if the given block ID exists in our block records."""
        pass

    @abstractmethod  # defined in Blockchain
    def new_block_published(self, short_id: bytearray) -> None:
        """Eventhandler for when a notification of a new block is received."""
        pass

    @abstractmethod  # defined in Blockchain
    def check_alive(self) -> None:
        """Raise an exception if this blockchain is not running."""
        pass

    def terminate_networking(self) -> None:
        """Shut down communications, cleaning up resources."""
        self.pubsub_listener.terminate(True)
        self.peer_monitor.terminate(True)
        logger.info(f"{self.name[:10]}: Shut down networking.")


def renew_ipfs_pin_cache() -> bool:
    """Update our cache of pinned IPFS content."""
    # logger.debug("SCH: Renewing IPFS pins cache...")
    ipfs.files.list_pins(cids_only=True)
    return False
