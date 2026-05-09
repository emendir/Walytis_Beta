"""Script to import project source for tests."""

import os

from emtest import (
    are_we_in_docker,
    assert_is_loaded_from_source,
)
from testing_paths import EMBEDDED_DIR, SRC_DIR
from testing_configs import PEERS_LISTING_DUR


def load_walytis() -> None:
    """Load Walytis modules."""
    # ensure IPFS is initialised via Walytis_Beta.networking, not walytis_beta_api
    from walytis_beta_tools._experimental.config import (  # noqa PLC0415
        WalytisTestModes,
        get_walytis_test_mode,
    )

    match get_walytis_test_mode():
        case WalytisTestModes.EMBEDDED:
            os.environ["WALYTIS_BETA_API_TYPE"] = "WALYTIS_BETA_DIRECT_API"
        case WalytisTestModes.USE_BRENTHY:
            os.environ["WALYTIS_BETA_API_TYPE"] = "WALYTIS_BETA_BRENTHY_API"
        case WalytisTestModes.RUN_BRENTHY:
            os.environ["WALYTIS_BETA_API_TYPE"] = "WALYTIS_BETA_BRENTHY_API"
        case _:
            raise Exception(f"Unhandled test mode: {get_walytis_test_mode()}")

    import walytis_beta_embedded  # noqa PLC0415
    import walytis_beta_api  # noqa PLC0415
    import walytis_beta_tools  # noqa PLC0415

    if not are_we_in_docker():
        assert_is_loaded_from_source(EMBEDDED_DIR, walytis_beta_embedded)
        assert_is_loaded_from_source(SRC_DIR, walytis_beta_api)
        assert_is_loaded_from_source(SRC_DIR, walytis_beta_tools)
    walytis_appdata_path = os.path.abspath(".blockchains")
    walytis_beta_embedded.set_appdata_dir(walytis_appdata_path)
    print(f"Walytis Appdata: {walytis_appdata_path}")

    import walytis_beta

    walytis_beta.networking.PUBSUB_PEERS_CHECK_INTERVALL_S = (
        PEERS_LISTING_DUR  # for tests
    )
