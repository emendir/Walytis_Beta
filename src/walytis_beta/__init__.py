"""a nonlinear blockchain type."""

# exposing the Walytis_Beta  in the way that Brenthy can find it
# pylint: disable=unused-variable
from walytis_beta_tools.log import logger
from walytis_beta_tools.versions import WALYTIS_BETA_CORE_VERSION as version

from .networking import ipfs
from .walytis_beta import Blockchain, run_blockchains, terminate
from .walytis_beta_api_terminal import add_eventhandler, api_request_handler
from .walytis_beta_appdata import get_walytis_appdata_dir, set_appdata_dir
