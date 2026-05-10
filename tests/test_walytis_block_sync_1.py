"""Test that Walytis blockchains' blocks get synchronised across nodes.

Make sure brenthy isn't running before you run these tests.
Make sure the brenthy docker image is up to date.
Don't run pytest yet, as test_joining() always fails then for some reason.
Simply execute this script instead.

If testing is interrupted and the docker container isn't closed properly
and the next time you run this script you get an error reading:
    docker: Error response from daemon: Conflict.
    The container name "/brenthy_test" is already in use by container

run the following commands to stop and remove the unterminated container:
    docker stop $(docker ps -aqf "name=^brenthy_test$")
    docker rm $(docker ps -aqf "name=^brenthy_test$")
"""

import time
from datetime import datetime

import _auto_run_with_pytest  # noqa
import pytest
import testing_utils
from brenthy_docker import BrenthyDocker, delete_containers
from brenthy_tools_beta import log
from conftest import logger_tests as logger
from build_docker import build_docker_image
from emtest import await_thread_cleanup, polite_wait
from testing_configs import PEERS_LISTING_DUR
from testing_utils import (
    cleanup_ipfs,
    collect_all_test_logs,
    get_rebuild_docker,
    run_walytis,
    shared_data,
    stop_walytis,
)

import walytis_beta_api
from walytis_beta_api import Block
from walytis_beta_tools._experimental.ipfs_interface import ipfs
from walytis_beta_tools.exceptions import NoSuchBlockchainError

REBUILD_DOCKER = True  # overriden by environment variable
REBUILD_DOCKER = get_rebuild_docker(REBUILD_DOCKER)  # override if EnvVar set
NUMBER_OF_FIND_ATTEMPTS = 10
NUMBER_OF_JOIN_ATTEMPTS = 10
SYNC_DUR_CREATE = 10
SYNC_DUR_JOIN = 20
SYNC_DUR_AWAKE = 30
DOCKER_CONTAINER_NAME = "test_walytis_sync_1"
NUMBER_OF_CONTAINERS = 2
# enable/disable breakpoints when checking intermediate test results

# automatically remove all docker containers after failed tests
DELETE_ALL_BRENTHY_DOCKERS = True


if True:
    # import run
    import run

    run.TRY_INSTALL = False
    # print("PWB")
    from brenthy_docker.brenthy_docker import BrenthyDocker, delete_containers
    from build_docker import build_docker_image

    import walytis_beta_api


def test_preparations() -> None:
    """Get everything needed to run the tests ready."""
    if DELETE_ALL_BRENTHY_DOCKERS:
        print("Deleting docker containers...")
        delete_containers(
            image="local/brenthy_testing",
            container_name_substr=DOCKER_CONTAINER_NAME,
        )

    if REBUILD_DOCKER:
        build_docker_image(verbose=False)

    # create the docker containers we will run tests with,
    # but don't run brenthy on them yet
    logger.info("Preparing Docker containers...")
    shared_data.brenthy_dockers = []
    for i in range(NUMBER_OF_CONTAINERS):
        shared_data.brenthy_dockers.append(
            BrenthyDocker(
                image="local/brenthy_testing",
                container_name=DOCKER_CONTAINER_NAME + "0" + str(i),
                auto_run=False,
            )
        )
    logger.info("Running Walytis...")
    run_walytis()  # run brenthy on this operating system
    logger.info("Deleting old blockchains...")
    # if "TestingOnboarding" in walytis_beta_api.list_blockchain_names():
    #     walytis_beta_api.delete_blockchain("TestingOnboarding")
    testing_utils.delete_blockchains()  # clean up after failed tests


def on_block_received(block: Block) -> None:
    """Eventhandler for newly created blocks on the test's blockchain."""
    pass


def get_docker_latest_block_content(
    docker_container: BrenthyDocker,
) -> str:
    """Get the content of the latest block on the specified container."""
    return docker_container.run_python_code(
        ";".join(
            [
                "import walytis_beta_api",
                f"bc = walytis_beta_api.Blockchain("
                f"'{shared_data.blockchain.blockchain_id}')",
                "block=bc.get_block(-1)",
                "print((block.content.decode() if 'genesis' not in block.topics else 'No new block!'))",
                "bc.terminate()",
            ]
        ),
        print_output=True,
    ).strip("\n")


def ipfs_connect_to_container(index: int) -> bool:
    """Try to connect to the specified docker container via IPFS."""
    for i in range(NUMBER_OF_FIND_ATTEMPTS):
        if ipfs.peers.find(shared_data.brenthy_dockers[index].ipfs_id):
            return True
    return False


def docker_join_blockchain(index: int) -> bool:
    """Try to make the specified docker container join the test blockchain."""
    blockchain = shared_data.blockchain
    if not blockchain:
        pytest.skip("No blockchain created.")
    brenthy_dockers = shared_data.brenthy_dockers
    invitation = blockchain.create_invitation(one_time=False, shared=True)
    join_python_code = (
        "import walytis_beta_api;"
        f"walytis_beta_api.join_blockchain('{invitation}')"
    )
    test_join_python_code = (
        "import walytis_beta_api;"
        f"print('{blockchain.blockchain_id}' in "
        "walytis_beta_api.list_blockchain_ids())"
    )
    for i in range(NUMBER_OF_JOIN_ATTEMPTS):
        brenthy_dockers[index].run_python_code(
            join_python_code, print_output=False
        )
        result = (
            brenthy_dockers[index]
            .run_python_code(test_join_python_code, print_output=False)
            .split("\n")[-1]
        )

        if result == "True":
            if i > 0:
                print("Number of failed join attempts:", i)
            return True
    return False


def test_sync_block_creation() -> None:
    """Test that blocks are synchronised to other nodes when created."""
    brenthy_dockers = shared_data.brenthy_dockers
    shared_data.blockchain = walytis_beta_api.Blockchain.create(
        "TestingOnboarding",
        block_received_handler=on_block_received,
        app_name="test_onboarding.py",
    )
    blockchain = testing_utils.shared_data.blockchain

    brenthy_dockers[0].start()
    assert ipfs_connect_to_container(0), "ipfs.peers.find"
    assert docker_join_blockchain(0), "join_blockchain"

    blockchain.add_block("DUMMY".encode())
    blockchain.add_block("Test1".encode())

    num_tries = SYNC_DUR_CREATE // 5  # target approx 5-sec sleeps
    for _ in range(num_tries):
        time.sleep(SYNC_DUR_CREATE / num_tries)  # approx. 5 sec
        result = get_docker_latest_block_content(brenthy_dockers[0])
        result = [line for line in result.split("\n") if line][-1]
        success = result == "Test1"
        if success:
            break
    assert success, "synchronised to peer on block creation"
    brenthy_dockers[0].stop()


def test_sync_on_join() -> None:
    """Test that blocks are synchronised to other nodes when joining."""
    blockchain = shared_data.blockchain
    if not blockchain:
        pytest.skip("No blockchain created.")
    brenthy_dockers = shared_data.brenthy_dockers
    time.sleep(2)
    logger.info("Starting docker 1...")
    brenthy_dockers[1].start()

    assert ipfs_connect_to_container(1), "ipfs.peers.find"
    assert docker_join_blockchain(1), "join_blockchain"
    logger.info("Started docker 1!")

    num_tries = SYNC_DUR_JOIN // 5  # target approx 5-sec sleeps
    for _ in range(num_tries):
        time.sleep(SYNC_DUR_JOIN / num_tries)  # approx. 5 sec
        logger.info("Getting docker's latest block...")
        result = get_docker_latest_block_content(brenthy_dockers[1])
        result = [line for line in result.split("\n") if line][-1]

        success = result == "Test1"
        if success:
            break
    assert success, "synchronised to peer on joining"


def test_sync_on_awake() -> None:
    """Test that blocks are synchronised to other nodes when coming online."""
    blockchain = shared_data.blockchain
    if not blockchain:
        pytest.skip("No blockchain created.")
    brenthy_dockers = shared_data.brenthy_dockers
    # test getting latest blocks on awaking
    logger.info("Stopping docker 1...")
    brenthy_dockers[1].stop()
    logger.info("Adding blocks to blockchain...")
    blockchain.add_block("DUMMY".encode())
    blockchain.add_block("Test2".encode())
    polite_wait(2)
    logger.info("Restarting docker 1...")
    brenthy_dockers[1].restart()
    brenthy_dockers[1].await_ipfs_and_brenthy()
    logger.info("Restarted docker 1!")

    num_tries = SYNC_DUR_AWAKE // 5  # target approx 5-sec sleeps
    for _ in range(num_tries):
        time.sleep(SYNC_DUR_AWAKE / num_tries)  # approx. 5 sec
        result = get_docker_latest_block_content(brenthy_dockers[1])
        result = [line for line in result.split("\n") if line][-1]
        success = result == "Test2"
        if success:
            break
    assert success, "synchronised to peer on awaking"


def test_get_peers() -> None:
    """Test that we can get a list of connected nodes."""
    blockchain = shared_data.blockchain
    if not blockchain:
        pytest.skip("No blockchain created.")
    brenthy_dockers = shared_data.brenthy_dockers

    logger.info("Restarting all dockers...")
    for container in brenthy_dockers:
        container.restart()
    for container in brenthy_dockers:
        container.await_ipfs_and_brenthy()
    polite_wait(PEERS_LISTING_DUR)
    peers = blockchain.get_peers()

    # we're testing for if ANY docker peer is listed, because
    # IPFS' pubsub HTTP RPC system isn't reliable enough to test if ALL are
    peers_found = False
    for container in brenthy_dockers:
        if container.ipfs_id in peers:
            peers_found = True
    assert peers_found, "get_peers"


def test_cleanup(
    test_module_name: str,
    test_module_start_time: datetime,
    test_report_dirs: list[str],
) -> None:
    """Ensure all resources and threads used by tests are cleaned up."""
    blockchain = shared_data.blockchain
    log.debug("test: deleting blockhain")
    if blockchain:
        blockchain.terminate()
        try:
            walytis_beta_api.delete_blockchain(blockchain.blockchain_id)
        except NoSuchBlockchainError:
            pass
    stop_walytis()
    cleanup_ipfs()
    collect_all_test_logs(
        test_module_name,
        shared_data.brenthy_dockers,
        test_report_dirs,
        test_module_start_time,
    )
    assert await_thread_cleanup(timeout=5)
