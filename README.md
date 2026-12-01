# pairwise-screenshot-region-picker

## 领域

应用开发

## 主题

多屏截图选区与录屏时基

## 说明

选区按屏幕坐标系归并、预览按采集帧冻结、录屏按时间戳对齐。

## 目录

- `desktop/__init__.py`
- `desktop/screenpick.py`：15 个待实现函数，当前全部抛出 `NotImplementedError`
- `tests/test_screenpick.py`：15 个参数化用例
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q
```

初始状态：15 个用例全部失败。
