: Two WATCH statements for the same limit. One condition reads a RANGE variable, the
: other calls a FUNCTION that computes the limit from a RANGE and a GLOBAL variable.

NEURON {
    RANGE thresh, limit, t_var, t_func
    GLOBAL offset
}

PARAMETER {
    thresh = 0
}

ASSIGNED {
    v
    offset : assigned below, so it is thread specific if THREADSAFE
    limit
    t_var
    t_func
}

INITIAL {
    offset = 5
    limit = thresh + offset
    t_var = -1
    t_func = -1
    net_send(0, 1)
}

FUNCTION flimit(x) {
    flimit = thresh + offset + x
}

NET_RECEIVE(w) {
    if (flag == 1) {
        WATCH (v > limit) 2
        WATCH (v > flimit(0)) 3
    } else if (flag == 2) {
        t_var = t
    } else if (flag == 3) {
        t_func = t
    }
}
