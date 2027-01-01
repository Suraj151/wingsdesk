"""Every test process, and every WingsDesk it starts, is in a closed group of its own on the network: it never finds or
invites a real WingsDesk on the same network, and a real one never finds it (wingsdesk/sharing/nearby.py GROUP)."""
import os
import secrets

from tests.loopback import sitecustomize as loopback

os.environ.setdefault("WINGSDESK_NEARBY_GROUP", "test-" + secrets.token_hex(6))
loopback.children()
