import json
from tqdm import tqdm
from dataclasses import dataclass
from datetime import datetime, timedelta

import _auto_run_with_pytest  # noqa
import pytest
from brenthy_tools_beta.utils import string_to_time
from emtest import polite_wait
from testing_utils import (
    cleanup_ipfs,
    collect_all_test_logs,
    stop_walytis,
)

if True:
    from datetime import timedelta

    from brenthy_docker import BrenthyDocker, delete_containers
    from build_docker import build_docker_image
    from conftest import get_rebuild_docker, logger_tests
    from emtest import await_thread_cleanup


# walytis_beta_api.log.PRINT_DEBUG = True
NUMBER_OF_JOIN_ATTEMPTS = 10
DOCKER_CONTAINER_NAME = "test_walytis_clocks"
REBUILD_DOCKER = True  # overriden by environment variable
REBUILD_DOCKER = get_rebuild_docker(REBUILD_DOCKER)  # override if EnvVar set

# if you do not have any other important brenthy docker containers,
# you can set this to true to automatically remove unpurged docker containers
# after failed tests
DELETE_ALL_BRENTHY_DOCKERS = True
SYNC_DUR = 50

# Timeouts (seconds) for Python code executed inside containers.
# Without these, an IPFS download stall (e.g. swarm connectivity not yet
# established between containers) hangs the entire test run.
CREATE_TIMEOUT = 30
JOIN_TIMEOUT = 60
CHECK_TIMEOUT = 30

PYTHON_FAKETIME_CMD = (
    "set -a && source /opt/Brenthy/Brenthy.env && set +a && /bin/python3"
)

TIMEDELTA = timedelta(days=1)


@dataclass
class BlockchainInfo:
    blockchain_id: str
    appdata_cid: str
    creation_time: datetime


class SharedData:
    """Structure for storing data shared between test functions."""

    def __init__(self):
        self.brenthy_docker_1: BrenthyDocker | None = None
        self.brenthy_docker_2: BrenthyDocker | None = None
        self.brenthy_docker_3: BrenthyDocker | None = None
        self.blockchain_id: str | None = None
        self.appdata_cid: str | None = None
        self.blockchain_1: BlockchainInfo | None = None
        self.blockchain_2: BlockchainInfo | None = None
        self.blockchain_3: BlockchainInfo | None = None


shared_data = SharedData()


@pytest.mark.dependency()
def test_preparations() -> None:
    """Get everything needed to run the tests ready."""
    logger_tests.info("Running preps...")
    if DELETE_ALL_BRENTHY_DOCKERS:
        logger_tests.info(
            "Deleting old docker containers matching %s...",
            DOCKER_CONTAINER_NAME,
        )
        delete_containers(
            image="local/brenthy_testing",
            container_name_substr=DOCKER_CONTAINER_NAME,
        )

    if REBUILD_DOCKER:
        logger_tests.info("Rebuilding docker image local/brenthy_testing...")
        build_docker_image(verbose=False)
    logger_tests.info("Creating docker containers...")

    # skip IPFS check to avoid dependence
    shared_data.brenthy_docker_2 = BrenthyDocker(
        image="local/brenthy_testing",
        container_name=f"{DOCKER_CONTAINER_NAME}_2",
        auto_run=True,
        await_ipfs=False,
        await_brenthy=False,
    )
    shared_data.brenthy_docker_3 = BrenthyDocker(
        image="local/brenthy_testing",
        container_name=f"{DOCKER_CONTAINER_NAME}_3",
        auto_run=True,
        await_ipfs=False,
        await_brenthy=False,
    )
    shared_data.brenthy_docker_1 = BrenthyDocker(
        image="local/brenthy_testing",
        container_name=f"{DOCKER_CONTAINER_NAME}_1",
        auto_run=True,
        await_ipfs=False,
        await_brenthy=False,
    )

    # Wait till brenthy update blockchain migration for docker has completed
    logger_tests.info("Awaiting initial brenthy boot on containers 2 & 3...")
    shared_data.brenthy_docker_2.await_brenthy()
    shared_data.brenthy_docker_3.await_brenthy()

    logger_tests.info(
        "Applying clock offsets: docker_2=+%s, docker_3=-%s",
        TIMEDELTA,
        TIMEDELTA,
    )
    shared_data.brenthy_docker_2.set_brenthy_clock_offset(TIMEDELTA)
    shared_data.brenthy_docker_3.set_brenthy_clock_offset(-1 * TIMEDELTA)

    logger_tests.info("Awaiting brenthy on container 1...")
    shared_data.brenthy_docker_1.await_brenthy()

    # set_brenthy_clock_offset() restarts brenthy but does not wait for it.
    # Re-await brenthy on the offset containers so subsequent steps don't race.
    logger_tests.info(
        "Awaiting brenthy on containers 2 & 3 after clock-offset restart..."
    )
    shared_data.brenthy_docker_2.await_brenthy()
    shared_data.brenthy_docker_3.await_brenthy()

    # IPFS swarm connectivity between containers is needed for
    # test_join_blockchains (each container fetches another's appdata_cid via
    # IPFS). Containers were created with await_ipfs=False so this was never
    # established; do it now. await_ipfs() makes the host's IPFS swarm-connect
    # to the container, which then bridges container-to-container traffic.
    logger_tests.info(
        "Awaiting IPFS swarm connectivity for all three containers..."
    )
    shared_data.brenthy_docker_1.await_ipfs()
    shared_data.brenthy_docker_2.await_ipfs()
    shared_data.brenthy_docker_3.await_ipfs()

    # ensure each BrenthyDocker object knows its IPFS peer ID
    shared_data.brenthy_docker_1.get_ipfs_id()
    shared_data.brenthy_docker_2.get_ipfs_id()
    shared_data.brenthy_docker_3.get_ipfs_id()
    logger_tests.info(
        "Container IPFS IDs: 1=%s 2=%s 3=%s",
        shared_data.brenthy_docker_1.ipfs_id,
        shared_data.brenthy_docker_2.ipfs_id,
        shared_data.brenthy_docker_3.ipfs_id,
    )


@pytest.mark.dependency(depends=["test_preparations"])
def test_create_blockchains() -> None:
    logger_tests.info("Creating blockchain on container 1 (clock=normal)...")
    shared_data.blockchain_1 = docker_create_blockchain(
        shared_data.brenthy_docker_1
    )
    logger_tests.info(
        "Created blockchain_1 id=%s creation_time=%s",
        shared_data.blockchain_1.blockchain_id,
        shared_data.blockchain_1.creation_time,
    )
    logger_tests.info(
        "Creating blockchain on container 2 (clock=+TIMEDELTA)..."
    )
    shared_data.blockchain_2 = docker_create_blockchain(
        shared_data.brenthy_docker_2
    )
    logger_tests.info(
        "Created blockchain_2 id=%s creation_time=%s",
        shared_data.blockchain_2.blockchain_id,
        shared_data.blockchain_2.creation_time,
    )
    logger_tests.info(
        "Creating blockchain on container 3 (clock=-TIMEDELTA)..."
    )
    shared_data.blockchain_3 = docker_create_blockchain(
        shared_data.brenthy_docker_3
    )
    logger_tests.info(
        "Created blockchain_3 id=%s creation_time=%s",
        shared_data.blockchain_3.blockchain_id,
        shared_data.blockchain_3.creation_time,
    )
    blockchain_1 = shared_data.blockchain_1
    blockchain_2 = shared_data.blockchain_2
    blockchain_3 = shared_data.blockchain_3
    assert (
        blockchain_1.blockchain_id
        != blockchain_2.blockchain_id
        != blockchain_3.blockchain_id
    )
    assert (
        blockchain_1.appdata_cid
        != blockchain_2.appdata_cid
        != blockchain_3.appdata_cid
    )


@pytest.mark.dependency(depends=["test_create_blockchains"])
def test_clocks_are_desynced() -> None:
    delta_2_minus_1 = (
        shared_data.blockchain_2.creation_time
        - shared_data.blockchain_1.creation_time
    )
    delta_1_minus_3 = (
        shared_data.blockchain_1.creation_time
        - shared_data.blockchain_3.creation_time
    )
    logger_tests.info(
        "Clock-offset check: bc2 - bc1 = %s, bc1 - bc3 = %s "
        "(expected each > 0.9 * %s)",
        delta_2_minus_1,
        delta_1_minus_3,
        TIMEDELTA,
    )
    assert delta_2_minus_1 > 0.9 * TIMEDELTA
    assert delta_1_minus_3 > 0.9 * TIMEDELTA


@pytest.mark.dependency(depends=["test_clocks_are_desynced"])
def test_join_blockchains() -> None:
    join_pairs = [
        (shared_data.brenthy_docker_1, shared_data.blockchain_2, "1", "2"),
        (shared_data.brenthy_docker_1, shared_data.blockchain_3, "1", "3"),
        (shared_data.brenthy_docker_2, shared_data.blockchain_1, "2", "1"),
        (shared_data.brenthy_docker_2, shared_data.blockchain_3, "2", "3"),
        (shared_data.brenthy_docker_3, shared_data.blockchain_2, "3", "2"),
        (shared_data.brenthy_docker_3, shared_data.blockchain_1, "3", "1"),
    ]
    for container, blockchain, target, source in tqdm(join_pairs):
        logger_tests.info(
            "Joining on container %s from blockchain of container %s "
            "(blockchain_id=%s)...",
            target,
            source,
            blockchain.blockchain_id,
        )
        assert docker_join_blockchain(container, blockchain), (
            f"docker_{target} failed to join blockchain_{source} "
            f"({blockchain.blockchain_id})"
        )
        logger_tests.info(
            "Joined on container %s from blockchain of container %s.",
            target,
            source,
        )


@pytest.mark.dependency(depends=["test_join_blockchains"])
def test_block_sync() -> None:
    brenthy_docker_1 = shared_data.brenthy_docker_1
    brenthy_docker_2 = shared_data.brenthy_docker_2
    brenthy_docker_3 = shared_data.brenthy_docker_3
    blockchain_1 = shared_data.blockchain_1
    blockchain_2 = shared_data.blockchain_2
    blockchain_3 = shared_data.blockchain_3

    assert blockchain_1
    assert blockchain_2
    assert blockchain_3

    logger_tests.info("Waiting %ss for block sync...", SYNC_DUR)
    polite_wait(SYNC_DUR)

    check_pairs = [
        (brenthy_docker_1, blockchain_1, "1", "1"),
        (brenthy_docker_1, blockchain_2, "1", "2"),
        (brenthy_docker_1, blockchain_3, "1", "3"),
        (brenthy_docker_2, blockchain_1, "2", "1"),
        (brenthy_docker_2, blockchain_2, "2", "2"),
        (brenthy_docker_2, blockchain_3, "2", "3"),
        (brenthy_docker_3, blockchain_1, "3", "1"),
        (brenthy_docker_3, blockchain_2, "3", "2"),
        (brenthy_docker_3, blockchain_3, "3", "3"),
    ]
    success = True
    for container, blockchain, container_num, blockchain_num in check_pairs:
        logger_tests.info(
            "Checking blocks on container %s for blockchain_%s...",
            container_num,
            blockchain_num,
        )
        _success = docker_check_blocks(container, blockchain)
        logger_tests.info(
            f"CHECK: {container_num}, {blockchain_num}: {_success}"
        )
        if not _success:
            success = False
    assert success


DOCKER_CODE_PRELUDE = """
import os, sys
sys.path.append('/opt/Brenthy/Brenthy/blockchains/Walytis_Beta/tests/')
import docker_scripts
"""

DOCKER_CODE_CREATE_BLOCKCHAIN = f"""
{DOCKER_CODE_PRELUDE}
docker_scripts.docker_create_blockchain()
docker_scripts.docker_add_block("BLOCK_CONTENT_STR".encode(), "BLOCK_TOPIC")
blockchain_data = docker_scripts.docker_get_blockchain_data()
docker_scripts.docker_terminate_blockchain()
print("DOCKER", blockchain_data)
"""
DOCKER_CODE_JOIN_BLOCKCHAIN = f"""
{DOCKER_CODE_PRELUDE}
try:
    docker_scripts.docker_load_blockchain("BC_ID", "APPDATA_CID")
    docker_scripts.docker_add_block(
        "BLOCK_CONTENT_STR".encode(), "BLOCK_TOPIC")
    docker_scripts.docker_terminate_blockchain()
    print("DOCKER: 1")
except Exception as e:
    import traceback
    traceback.print_exc()
    print("DOCKER: 0")
"""

DOCKER_CODE_CHECK_BLOCKS = f"""

{DOCKER_CODE_PRELUDE}
docker_scripts.docker_load_blockchain("BC_ID", "APPDATA_CID")
success = True
try:
    assert docker_scripts.docker_does_block_topic_exist("BLOCK_TOPIC_1")
    assert docker_scripts.docker_does_block_topic_exist("BLOCK_TOPIC_2")
    assert docker_scripts.docker_does_block_topic_exist("BLOCK_TOPIC_3")
    print("Blocks from all three topics exist.")
except AssertionError:
    print("Not all expected blocks were found.")
    success = False

blockchain = docker_scripts.shared_data.blockchain

def get_block_from_topic(topic:str):
    results = [b for b in blockchain.get_blocks() if topic in b.topics]
    if results:
        return results[-1]

block_1= get_block_from_topic("BLOCK_TOPIC_1" )
block_2= get_block_from_topic("BLOCK_TOPIC_2" )
block_3= get_block_from_topic("BLOCK_TOPIC_3" )

from datetime import timedelta
TIMEDELTA=timedelta(seconds={TIMEDELTA.total_seconds()})
try:
    assert block_1, "BLOCK_TOPIC_1 wasn't sycronised."
    assert block_2, "BLOCK_TOPIC_2 wasn't sycronised."
    assert block_3, "BLOCK_TOPIC_3 wasn't sycronised."

except AssertionError:
    success = False
if success:
    try:
        assert block_1.creation_time - block_3.creation_time > 0.9*TIMEDELTA
        assert block_2.creation_time - block_1.creation_time > 0.9*TIMEDELTA
    except AssertionError:
        print(block_1.creation_time)
        print(block_2.creation_time)
        print(block_3.creation_time)
        print("Temporal relationships between block timestamps not as expected.")
        success = False
docker_scripts.docker_terminate_blockchain()
print('DOCKER: ', int(success))
"""


def docker_create_blockchain(
    container: BrenthyDocker,
) -> BlockchainInfo:
    docker_code_create_blockchain = DOCKER_CODE_CREATE_BLOCKCHAIN
    docker_code_create_blockchain = docker_code_create_blockchain.replace(
        "BLOCK_CONTENT_STR", container.container.name
    )
    docker_code_create_blockchain = docker_code_create_blockchain.replace(
        "BLOCK_TOPIC", container.container.name
    )
    logger_tests.info(
        "Running blockchain creation script on container %s (timeout=%ss)...",
        container.container.name,
        CREATE_TIMEOUT,
    )
    try:
        output = container.run_python_code(
            docker_code_create_blockchain,
            python_cmd=PYTHON_FAKETIME_CMD,
            timeout=CREATE_TIMEOUT,
            print_output=True,
        )
    except Exception as e:
        logger_tests.error(
            "Blockchain creation on container %s raised: %s",
            container.container.name,
            e,
        )
        raise

    try:
        last_line = [
            line.strip().strip("DOCKER: ")
            for line in output.split("\n")
            if line.strip().startswith("DOCKER")
        ][-1].strip()
        result = json.loads(last_line)
        blockchain_id = result["blockchain_id"]
        appdata_cid = result["appdata_cid"]
        creation_time = string_to_time(result["creation_time"])
    except (json.JSONDecodeError, IndexError):
        logger_tests.error(
            "Failed to parse blockchain creation output from container %s. "
            "Full output:\n%s",
            container.container.name,
            output,
        )
        raise Exception(
            "Failed to create blockchain in docker container "
            f"{container.container.name}."
        )
    return BlockchainInfo(blockchain_id, appdata_cid, creation_time)


def docker_join_blockchain(
    container: BrenthyDocker, blockchain: BlockchainInfo
) -> bool:
    docker_code_join_blockchain = DOCKER_CODE_JOIN_BLOCKCHAIN
    docker_code_join_blockchain = docker_code_join_blockchain.replace(
        "BC_ID", blockchain.blockchain_id
    )
    docker_code_join_blockchain = docker_code_join_blockchain.replace(
        "APPDATA_CID", blockchain.appdata_cid
    )
    docker_code_join_blockchain = docker_code_join_blockchain.replace(
        "BLOCK_CONTENT_STR", container.container.name
    )
    docker_code_join_blockchain = docker_code_join_blockchain.replace(
        "BLOCK_TOPIC", container.container.name
    )
    try:
        output = container.run_python_code(
            docker_code_join_blockchain,
            python_cmd=PYTHON_FAKETIME_CMD,
            timeout=JOIN_TIMEOUT,
            print_output=True,
        )
    except Exception as e:
        logger_tests.error(
            "Join script on container %s raised: %s",
            container.container.name,
            e,
        )
        return False

    docker_lines = [
        line.strip().removeprefix("DOCKER:").strip()
        for line in output.split("\n")
        if line.strip().startswith("DOCKER")
    ]
    if not docker_lines or docker_lines[-1] != "1":
        logger_tests.error(
            "Join script on container %s did not report success. Output:\n%s",
            container.container.name,
            output,
        )
        return False
    return True


def docker_check_blocks(
    container: BrenthyDocker, blockchain: BlockchainInfo
) -> bool:
    docker_code_check_blocks = DOCKER_CODE_CHECK_BLOCKS
    docker_code_check_blocks = docker_code_check_blocks.replace(
        "BC_ID", blockchain.blockchain_id
    )
    docker_code_check_blocks = docker_code_check_blocks.replace(
        "APPDATA_CID", blockchain.appdata_cid
    )
    docker_code_check_blocks = docker_code_check_blocks.replace(
        "BLOCK_TOPIC", DOCKER_CONTAINER_NAME
    )
    try:
        output = container.run_python_code(
            docker_code_check_blocks,
            python_cmd=PYTHON_FAKETIME_CMD,
            timeout=CHECK_TIMEOUT,
            print_output=True,
        )
    except Exception as e:
        logger_tests.error(
            "Block-check script on container %s raised: %s",
            container.container.name,
            e,
        )
        return False
    last_line = [
        line.strip().strip("DOCKER: ")
        for line in output.split("\n")
        if line.strip().startswith("DOCKER")
    ][-1].strip()
    match last_line:
        case "0":
            return False
        case "1":
            return True
        case _:
            logger_tests.error(
                "Unexpected output from block check on container %s. "
                "Output:\n%s",
                container.container.name,
                output,
            )
            raise Exception(
                "Unexpected output from checking blocks in docker container."
            )


def test_cleanup(
    test_module_name: str,
    test_module_start_time: datetime,
    test_report_dirs: list[str],
) -> None:
    """Ensure all resources and threads used by tests are cleaned up."""
    # shared_data.blockchain_1.terminate()
    # shared_data.blockchain_2.terminate()
    # shared_data.blockchain_3.terminate()
    stop_walytis()
    cleanup_ipfs()
    collect_all_test_logs(
        test_module_name,
        [
            shared_data.brenthy_docker_1,
            shared_data.brenthy_docker_2,
            shared_data.brenthy_docker_3,
        ],
        test_report_dirs,
        test_module_start_time,
    )
    assert await_thread_cleanup(timeout=5)
