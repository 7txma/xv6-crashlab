"""在这里修正两个有意简化的判据。请保持函数签名不变。"""


def can_lose(sites, keep, cut, lost):
    """W_cut 刚完成时能否丢失 lost 中的全部写入？写入编号从 1 开始。"""
    # TODO 1：sites[w] 表示 W_w 之后的屏障编号 0..3，keep 为四位开关。
    # 下面的版本把所有完成的写都当成了已持久化的写。
    return False


def classify(slot, generation, attempt, current_generation, active):
    """按实验指导书中的优先级判定完成通知，不能修改 active。"""
    # TODO 2：相同的槽位可能被复用，原设备的同一轮工作也可能被取消。
    if active is None or slot not in active.members:
        return 'stale-attempt'
    if slot in active.results:
        return 'duplicate'
    return 'accept'
