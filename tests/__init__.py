"""Every test process, and every WingsDesk it starts, is in a closed group of its own on the network: it never finds or
invites a real WingsDesk on the same network, and a real one never finds it (wingsdesk/sharing/nearby.py GROUP)."""
import os
import secrets

os.environ.setdefault("WINGSDESK_NEARBY_GROUP", "test-" + secrets.token_hex(6))
