"""Keep test state out of /config (not writable on CI runners or dev machines)."""
import os
import tempfile

os.environ.setdefault("CONFIG_DIR", tempfile.mkdtemp(prefix="mediamailer-test-"))
