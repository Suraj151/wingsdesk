"""How long one message may be, the same in every channel kind.

A member's computer refuses a received message longer than this (sharing/guest.py), so a team channel takes
the same, from its host too: what one can send, every member can read. Private channels have no lower limit.
"""

MESSAGE_CHARS = 65536
TOO_LONG = "This message cannot be sent. Shorten it or send it in parts."
# JSON may write one character as up to 12 bytes ("\\ud83d\\ude00"), plus room for the other fields.
MESSAGE_BYTES = MESSAGE_CHARS * 12 + 65536
