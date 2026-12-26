"""``python -m baton_cli``: the same as the ``baton`` command, used for detached background processes."""

import sys

from baton_cli.main import main

sys.exit(main())
