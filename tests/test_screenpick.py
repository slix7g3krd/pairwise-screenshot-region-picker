import pytest
import desktop.screenpick as mod

CASES = [
    ("scp_region_union", (1,)),
    ("scp_frame_freeze", (1,)),
    ("scp_record_timeline", (1,)),
    ("scp_color_space", (1,)),
    ("scp_hotkey_feedback", (1,)),
    ("scp_virtual_layout", (1,)),
    ("load_screenpick", (1,)),
    ("build_screenpick", (1,)),
    ("render_screenpick", (1,)),
    ("validate_screenpick", (1,)),
    ("metrics_screenpick", (1,)),
    ("audit_screenpick", (1,)),
    ("fallback_screenpick", (1,)),
    ("determinism_screenpick", (1,)),
    ("replay_screenpick", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
