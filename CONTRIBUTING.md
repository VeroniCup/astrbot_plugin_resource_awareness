# Contributing

欢迎提交问题反馈和小范围 Pull Request。请保持插件聚焦真实资源观测，避免加入人格、情绪或通用环境框架。

Report the AstrBot version, relevant plugin versions, reproduction steps and expected behavior. Remove API keys, account balances, session identifiers and private conversations from reports and logs.

For changes, add regression coverage for meaningful behavior and run:

```bash
python -m pip install -r requirements.txt ruff==0.15.22
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .
python scripts/build.py
```

Host and Mnemosyne source compatibility probes are optional and explicitly skip when their dependencies are absent. State which checks ran; do not describe mocked storage as live vector-database validation. Tests must not require real API credentials or spend account funds.

Keep changes focused, document configuration or compatibility changes in both READMEs, and update the changelog. Contributions are provided under this repository's MIT license.
