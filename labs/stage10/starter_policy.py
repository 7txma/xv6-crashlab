"""待完成的队列决策。这里仅能使用函数参数，不得读取测试或观察者。"""


def allocate(generation, cursor, tags, retired):
    """练习 4　按循环顺序选出安全的编号。必要时返回 None。"""
    return cursor  # 初始实现会立即重用编号


def admit(active, reply):
    """练习 5　判断一个可见的完成通知。"""
    return active is not None  # 初始实现只关心是否有在途请求


def retire(retired, active):
    """练习 6　处理成功或取消后的键。返回新的 frozenset。"""
    return retired  # 初始实现忘记了旧通知
