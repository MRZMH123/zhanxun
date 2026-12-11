"""Probe the Worker's configured MiMo endpoint with a small structured request."""
import json
import os
import sys
from http.client import HTTPException

from .b_engine.studio import InvalidInput, ModelError, TransientModelError, mimo_from_env


def main():
    try:
        model = mimo_from_env(timeout=45, attempts=1)
        result = model.generate('连接测试', {'instruction': '请按 template 原样回复一个 JSON 对象。',
                                         'template': {'ok': True}})
        try:
            valid = json.loads(result['text']) == {'ok': True}
        except ValueError:
            valid = False
        if not valid:
            raise ModelError('expected a JSON object matching the probe template')
    except (InvalidInput, ModelError, TransientModelError) as exc:
        print(f'MiMo connection check failed: {exc}', file=sys.stderr)
        return 1
    except (HTTPException, OSError):
        print('MiMo connection check failed: interrupted network response', file=sys.stderr)
        return 1
    print(f'MiMo connection OK: {model.model}')
    mode = os.getenv('MODEL_MODE', 'mimo')
    if mode != 'mimo':
        print(f'Worker MODEL_MODE={mode}. Set MODEL_MODE=mimo to use this model for orders.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
