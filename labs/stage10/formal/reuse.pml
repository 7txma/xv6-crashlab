/* Independent Promela model, written for this exercise.
 * One live request, two generations, N tags, one outstanding drain.
 * Compile with -DWATCH to check response after cancellation/reset cease.
 * -DUNSAFE, -DREJECT, -DLOST and -DCOVER are separate controls.
 */
#ifndef N
#define N 2
#endif
#if N < 1 || N > 4
#error N_must_be_in_1_to_4
#endif
#define NONE (2*N)
#define KEY (gen*N + cursor)
#define BUSY (draining || live != NONE)
#define BIT(k) (1 << (k))

byte gen, cursor, live = NONE, retired;
bool draining, expired;
/* Only the transport reads this duplicate-delivery mask. */
byte late;
/* Mark any pending call. While marked, no one can cancel or reset it. */
bool marked;
byte scans;
bool accepted;

/* Enumerate complete labelled edges only in the safety build. An ignored
 * input still contributes a self-loop with its particular event label.
 */
inline observe(code) {
#ifdef LIST_STATES
    printf("EDGE %d %d %d %d %d %d %d %d ", gen, cursor, live, retired, draining, expired, late, code)
#else
    skip
#endif
}

inline allocate() {
    scans = 0;
    do
    :: scans == N -> break
    :: else ->
#ifdef UNSAFE
        break
#else
        if
        :: (retired & BIT(KEY)) == 0 -> break
        :: else -> cursor = (cursor+1)%N; scans++
        fi
#endif
    od;
    if
    :: scans == N -> draining = true
    :: else ->
        live = KEY;
        cursor = (cursor+1)%N;
        draining = false
    fi;
    scans = 0;
    expired = false
}

inline retire() {
    if
    :: live != NONE ->
        retired = retired | BIT(live);
        late = late | BIT(live);
        live = NONE;
        expired = false
    :: else -> skip
    fi
}

/* Exactly the same decision on both delivery paths. No provenance bit. */
inline deliver(wire) {
#ifdef REJECT
    accepted = false
#else
    accepted = live != NONE && live == wire;
    if
    :: accepted -> retire()
    :: else -> skip
    fi
#endif
}

inline duplicate(k) {
    observe(6+k);
    deliver(k);
    assert(!accepted);
    accepted = false
}

inline boundary() {
    assert(!(draining && live != NONE));
    assert(!expired || BUSY);
    assert(!marked || BUSY);
    assert((late & retired) == late);
#ifndef UNSAFE
    assert(live == NONE || (late & BIT(live)) == 0);
#endif
#ifdef LIST_STATES
    printf("%d %d %d %d %d %d %d\n", gen, cursor, live, retired, draining, expired, late);
#endif
}

active proctype Environment() {
    do
    :: d_step { !BUSY -> observe(0); allocate(); boundary() }
    :: d_step { BUSY -> observe(0); boundary() }
    :: d_step { !marked && live != NONE -> observe(1); retire(); boundary() }
    :: d_step { live == NONE -> observe(1); boundary() }
    :: d_step { !marked && !draining ->
                observe(2); retire(); gen = 1-gen; cursor = 0; boundary() }
    :: d_step { draining -> observe(2); boundary() }
    :: d_step { BUSY -> observe(3); expired = true; boundary() }
    :: d_step { !BUSY -> observe(3); boundary() }
    :: d_step { !draining -> observe(4); boundary() }
#ifdef WATCH
    :: d_step { !marked && BUSY -> marked = true; boundary() }
#endif
    :: d_step { (late & BIT(0)) != 0 -> duplicate(0); boundary() }
    :: d_step { (late & BIT(1)) != 0 -> duplicate(1); boundary() }
#if N >= 2
    :: d_step { (late & BIT(2)) != 0 -> duplicate(2); boundary() }
    :: d_step { (late & BIT(3)) != 0 -> duplicate(3); boundary() }
#endif
#if N >= 3
    :: d_step { (late & BIT(4)) != 0 -> duplicate(4); boundary() }
    :: d_step { (late & BIT(5)) != 0 -> duplicate(5); boundary() }
#endif
#if N >= 4
    :: d_step { (late & BIT(6)) != 0 -> duplicate(6); boundary() }
    :: d_step { (late & BIT(7)) != 0 -> duplicate(7); boundary() }
#endif
    od
}

/* A trusted drain covers both generations. Weak process fairness can be
 * applied independently to this process and to the current-request server.
 */
active proctype Fence() {
    do
    :: d_step {
#ifdef LOST
        false ->
#else
        draining ->
#endif
#ifdef COVER
        assert(!marked);
#endif
        observe(4);
        late = 0;
        retired = 0;
        allocate();
        boundary()
    }
    od
}

active proctype Current() {
    do
    :: d_step {
        live != NONE ->
        observe(5);
        deliver(live);
        if
        :: accepted -> marked = false
        :: else -> skip
        fi;
        accepted = false;
        boundary()
    }
    od
}

#ifdef WATCH
ltl response { [] (marked -> <> !marked) }
#endif
