from netbox_compare.priority import apply_order, move


def test_unsaved_items_keep_file_order_after_saved_ones():
    assert apply_order(["a", "b", "c", "d"], ["c", "gone", "a"], str) == ["c", "a", "b", "d"]
    assert apply_order(["a", "b"], [], str) == ["a", "b"]


def test_move():
    assert move(["a", "b", "c"], "c", up=True) == ["a", "c", "b"]
    assert move(["a", "b", "c"], "a", up=False) == ["b", "a", "c"]
    assert move(["a", "b"], "a", up=True) == ["a", "b"]
    assert move(["a", "b"], "b", up=False) == ["a", "b"]
    assert move(["a", "b"], "missing", up=True) == ["a", "b"]
