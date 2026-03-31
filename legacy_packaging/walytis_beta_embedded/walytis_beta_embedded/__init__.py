"""The library for interacting with Walytis.

This package contains the blockchain-application developer's API for
interacting with Walytis, as well as utilities common to both Walytis and
`walytis_beta_api`.
"""

import os

# os.environ["USE_IPFS_NODE"] = "true"
_WALYTIS_BETA_API_TYPE = os.getenv("WALYTIS_BETA_API_TYPE")
if not _WALYTIS_BETA_API_TYPE:
    # if environment variable wasn't set, use default
    os.environ["WALYTIS_BETA_API_TYPE"] = "WALYTIS_BETA_DIRECT_API"
    os.environ["AUTO_LOAD_BAP_MODULES"] = "false"

_WALYTIS_BETA_DATA_DIR = os.getenv("WALYTIS_BETA_DATA_DIR", "")
# if not _WALYTIS_BETA_DATA_DIR:
#     WALYTIS_BETA_DATA_DIR = "."
import walytis_beta_api
from walytis_beta import (
    get_walytis_appdata_dir,
    run_blockchains,
    set_appdata_dir,
    terminate,
)
from walytis_beta_api import (
    Block,
    Blockchain,
    BlocksListener,
    create_block,
    create_blockchain,
    create_invitation,
    decode_long_id,
    decode_short_id,
    delete_blockchain,
    delete_invitation,
    get_and_read_block,
    get_block,
    get_blockchain_data,
    get_blockchain_id,
    get_blockchain_name,
    get_invitations,
    get_latest_blocks,
    get_walytis_beta_api_version,
    get_walytis_beta_api_version_string,
    get_walytis_beta_version,
    get_walytis_beta_version_string,
    is_block_known,
    join_blockchain,
    join_blockchain_from_cid,
    join_blockchain_from_zip,
    list_blockchain_ids,
    list_blockchain_names,
    list_blockchains,
    read_block,
    short_from_long_id,
)
from walytis_beta_tools._experimental.ipfs_interface import ipfs
from walytis_beta_tools.exceptions import (
    BlockchainAlreadyExistsError,
    BlockCreationError,
    BlockIntegrityError,
    BlockNotFoundError,
    JoinFailureError,
    NoSuchBlockchainError,
    NoSuchInvitationError,
    WalytisBugError,
    WalytisReplyDecodeError,
)
from walytis_beta_tools.versions import (
    _WALYTIS_BETA_PACKAGE_VERSION,
    WALYTIS_BETA_API_PROTOCOL_VERSION,
    WALYTIS_BETA_API_VERSION,
    WALYTIS_BETA_CORE_VERSION,
    WALYTIS_BETA_PROTOCOL_VERSION,
)

if _WALYTIS_BETA_DATA_DIR:
    set_appdata_dir(_WALYTIS_BETA_DATA_DIR)
