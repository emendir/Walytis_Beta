"""The networking machinery of the Block class."""

# from random import seed
# from random import randint
import json
import os
from tempfile import NamedTemporaryFile
from typing import Callable

from brenthy_tools_beta.utils import (  # pylint: disable=unused-import
    bytes_to_string,
)

from walytis_beta_tools import block_model
from walytis_beta_tools.log import logger_networking as logger

from .networking import ipfs
from .scheduler import get_scheduler

PREFERRED_HASH_ALGORITHM = "sha512"


def _submit_publish(fn: Callable, *args) -> None:  # noqa: ANN002
    """Submit fire-and-forget block publish/pin/announce work to the scheduler.

    Tolerates RuntimeError from submitting after the scheduler has been
    terminated or after the interpreter has begun shutting down — the work
    is no longer meaningful on those paths.
    """
    try:
        get_scheduler().add_task(fn, args)
    except RuntimeError as e:
        logger.debug(f"Skipping publish submit during shutdown: {e}")


class Block(block_model.Block):
    """The Walytis_Beta block.

    The networking functionality is defined in this child class,
    its parent block_model.Block contains the more fundamental functionality.
    """

    def publish_and_generate_id(
        self, blockchain_id: str, skip_pubsub: bool = False
    ) -> None:
        """Publish this block, generating its long ID."""
        # make sure all the necessary components of the short_id have been set
        if not (len(self.creator_id) != 0 and len(self._content_hash) != 0):
            return

        if not (len(self.file_data) > 0):
            error_message = "Block.publish_file_data: file_data is empty"
            logger.error(error_message)
            raise ValueError(error_message)

        logger.info("Publishing file...")
        tempf = NamedTemporaryFile(delete=False)
        tempf.write(self.file_data)
        tempf.close()

        # check against CID conflicts before publishing
        cid = ipfs.files.predict_cid(tempf.name)
        if cid in ipfs.files.list_pins(cache_age_s=1000):
            logger.error(
                "Block.publish_file_data: "
                "IPFS content with this CID already exists!"
            )
            raise IpfsCidExistsError()

        # publish blockfile on IPFS
        _cid = ipfs.files.publish(tempf.name)
        os.remove(tempf.name)

        self._ipfs_cid = cid
        logger.debug("Block: generating ID...")
        self.generate_id()

        def _publish(long_id: str) -> None:
            logger.debug("Publishing...")
            ipfs.files.pin(cid)
            if not skip_pubsub:
                # Publish a PubSub message about the new block.
                logger.debug("Block: announcing on pubsub")
                if not long_id:
                    raise Exception("Announce block on PubSub: empty block ID")
                data = json.dumps(
                    {
                        "message": "New block!",
                        "block_id": bytes_to_string(long_id),
                    }
                ).encode()

                ipfs.pubsub.publish(blockchain_id, data)
            logger.debug("Published!")

        _submit_publish(_publish, self.long_id)


class IpfsCidExistsError(Exception):
    """When publishing a new block but the intended IPFS CID already exists."""

    message = "An IPFS file with this content ID already exists!"

    def __str__(self):
        """Get this exception's error message."""
        return self.message
