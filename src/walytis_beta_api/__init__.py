"""The library for interacting with Walytis.

This package contains the blockchain-application developer's API for
interacting with Walytis, as well as utilities common to both Walytis and
`walytis_beta_api`.
"""

from brenthy_tools_beta.brenthy_api import (
    get_brenthy_version,
    get_brenthy_version_string,
)

from walytis_beta_tools.block_model import (
    Block,
    decode_long_id,
    decode_short_id,
    short_from_long_id,
)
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
from walytis_beta_tools.log import logger
from walytis_beta_tools.versions import (
    WALYTIS_BETA_API_PROTOCOL_VERSION,
    WALYTIS_BETA_API_VERSION,
    WALYTIS_BETA_CORE_VERSION,
    WALYTIS_BETA_PROTOCOL_VERSION,
)

from .blockchain_model import Blockchain
from .walytis_beta_interface import (
    BlocksListener,
    create_block,
    create_blockchain,
    create_invitation,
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
)
