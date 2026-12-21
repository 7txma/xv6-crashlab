/*
 * CrashLab teaching probe. Compiled into a private copy of kernel/log.c.
 * One CPU, one marked B4, fresh VM for each schedule. No I/O is generated
 * by the *setup* of the simulated queue. At the target, a service event for
 * a live request really executes virtio_disk_flush(). A time-out never does.
 * A premature grant skips B4 in the throw-away kernel. Losing the clear is
 * a SEPARATE host crash model. No bogus virtio descriptor is ever submitted.
 */
extern int crashlab_armed;
void virtio_disk_flush(void);

enum cl_rule { CL_SLOT, CL_GEN, CL_TAG, CL_BOTH, CL_PAIR, CL_COARSE, CL_REJECT };
struct cl_plan {
  int boundary, rule, tags, target;
  const char *events;
};
#include "cl_plan.h" // inputs only, no expected decisions

struct cl_port {
  int gen, cursor, active;
  uint retired;
  int waiting, timeout;
};

static const struct cl_plan *cl_spec;
static int cl_boundary, cl_watch;

void
cl_arm_gate(int id)
{
  if(id < 1 || id > sizeof(cl_plans) / sizeof(cl_plans[0]))
    panic("gate schedule");
  cl_spec = &cl_plans[id-1];
  cl_boundary = cl_watch = 0;
}

static void
cl_put(struct cl_port *q, int rule)
{
  if(q->active >= 0 && (rule == CL_PAIR || rule == CL_COARSE))
    q->retired |= 1u << q->active;
  q->active = -1;
  q->timeout = 0;
}

static void
cl_submit(struct cl_port *q, int rule, int n)
{
  for(int j = 0; j < n; j++){
    int t = (q->cursor + j) % n, id = q->gen * n + t;
    uint forbid = rule == CL_COARSE ? (1u << t) | (1u << (t+n)) : 1u << id;
    if((q->retired & forbid) == 0){
      q->active = id;
      q->cursor = (t+1) % n;
      return;
    }
  }
  q->waiting = 1;
}

// The caller gives a wire field, never "old", "fresh", a schedule or a clock.
static int
cl_complete(struct cl_port *q, int rule, int n, int wire)
{
  if(q->active < 0 || rule == CL_REJECT)
    return 0;
  int hit = q->active == wire;
  if(rule == CL_SLOT)
    hit = 1;
  if(rule == CL_GEN)
    hit = q->active / n == wire / n;
  if(rule == CL_TAG)
    hit = q->active % n == wire % n;
  if(hit)
    cl_put(q, rule);
  return hit;
}

static void
cl_control(struct cl_port *q, int rule, int n, char op)
{
  if(op == 'T'){
    if(q->waiting || q->active >= 0)
      q->timeout = 1;
  } else if(q->waiting){
    if(op == 'D'){
      q->retired = 0;
      q->waiting = q->timeout = 0;
      cl_submit(q, rule, n);
    }
  } else if(op == 'S' && q->active < 0){
    cl_submit(q, rule, n);
  } else if(op == 'C' || op == 'R'){
    cl_put(q, rule);
    if(op == 'R'){
      q->gen ^= 1;
      q->cursor = 0;
    }
  }
}

static void
cl_stop(int reused)
{
  printk("CL_GATE_END %d\n", reused);
  for(;;) asm volatile("wfi");
}

static void
cl_after_slot(void)
{
  if(cl_watch)
    cl_stop(1);  // after bwrite(to) in the next transaction
}

static void
cl_at_b4(void)
{
  if(!crashlab_armed || ++cl_boundary != cl_spec->boundary){
    virtio_disk_flush();
    return;
  }

  struct cl_port q = {.active = -1};
  int n = cl_spec->tags, rule = cl_spec->rule, durable = 0;
  printk("CL_GATE_BEGIN %d %d %d %d\n", cl_boundary, rule, n, cl_spec->target);
  for(int i = 0; cl_spec->events[i]; i++){
    char event = cl_spec->events[i];
    int grant = 0;
    if(event == 'A'){
      grant = cl_complete(&q, rule, n, 0);  // simulated reply with (0, 0)
    } else if(event == 'G'){
      if(q.active >= 0){
        if(i >= cl_spec->target && !durable){
          virtio_disk_flush();
          durable = 1;
        }
        grant = cl_complete(&q, rule, n, q.active);
      }
    } else {
      cl_control(&q, rule, n, event);
    }
    printk("CL_STEP %d %d %d %d %d %d %d %d\n", i, q.gen, q.cursor,
           q.active, (int)q.retired, q.waiting, q.timeout, grant);
    if(i >= cl_spec->target && grant){
      cl_watch = 1;
      return;
    }
  }
  cl_stop(0);  // deterministic observation point, not a production wait loop
}
