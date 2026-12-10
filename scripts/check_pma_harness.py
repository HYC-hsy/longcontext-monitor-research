"""Run the current PMA production-path regression suite without model calls."""
import os
from pathlib import Path
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    sys.dont_write_bytecode = True
    os.chdir(root)
    import pytest
    return pytest.main(['-c', str(root/'pytest.pma.ini'), *sys.argv[1:]])


if __name__ == '__main__':
    raise SystemExit(main())
