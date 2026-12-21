"""Eight single-decision teaching mutants.

All receive just a Port and a Wire event, exactly like the student code.
The observer, event graph and service assumptions are unchanged.
"""
from .exhaust import World, dispatch, explore
from .protocol import Decision, Wire, step

FAULTS = {
    'forget_success': '只在取消时隔离，忘记成功后的重复通知',
    'forget_reset': '重建队列时清空所有隔离键',
    'reuse_timeout': '把计时器到期当成排空确认',
    'stray_ack': '收到未请求的确认也清空隔离键',
    'tag_only': '已经隔离二元组，接收时却只核对编号',
    'generation_only': '已经隔离二元组，接收时却只核对代次',
    'no_resume': '有效排空确认到达，漏掉等待中的请求',
    'reject_after_tick': '超时后拒绝无歧义的成功回复',
}


def mutant(name):
    if name not in FAULTS:
        raise ValueError(f'unknown mutant: {name}')

    def controller(port, wire, rule, tags):
        op = wire.op
        if name == 'reuse_timeout' and port.draining and op == 'tick':
            return step(port, Wire('drained'), rule, tags)
        if name == 'stray_ack' and not port.draining and op == 'drained':
            return Decision(port._replace(retired=frozenset()), 'clear')
        if name == 'no_resume' and port.draining and op == 'drained':
            return Decision(port, 'ignore')
        if op == 'reply' and port.active is not None:
            if name == 'reject_after_tick' and port.timeout:
                return Decision(port, 'ignore')
            if name in ('tag_only', 'generation_only'):
                field = 1 if name == 'tag_only' else 0
                if wire.token[field] == port.active[field]:
                    wire = Wire('reply', port.active)
        decision = step(port, wire, rule, tags)
        if name == 'forget_success' and decision.accepted:
            return decision._replace(state=decision.state._replace(retired=port.retired))
        if name == 'forget_reset' and decision.action == 'reset':
            return decision._replace(state=decision.state._replace(retired=frozenset()))
        return decision

    return controller


def fault_sweep(tags=2):
    return [dict(id=name, label=label, result=explore('guard', tags, controller=mutant(name)))
            for name, label in FAULTS.items()]


def witness_table(name, tags=2):
    faulty = mutant(name)
    r = explore('guard', tags, controller=faulty)
    events = r['shortest'] or r['service_witness'] or []
    world = World()
    lines = []
    for i, event in enumerate(events, 1):
        decision = dispatch(world, event, 'guard', tags, controller=faulty)
        world = decision.after
        state = world.port
        lines.append(f"{i:02} {event:10} {decision.decision.action:10} "
                     f"在途 {state.active}　隔离 {sorted(state.retired)}　"
                     f"排空等待 {state.draining}" + ('　误收' if decision.wrong else ''))
    return lines
