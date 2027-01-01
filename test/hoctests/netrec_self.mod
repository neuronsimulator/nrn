NEURON {
    POINT_PROCESS NetRecSelf
    RANGE events, selfevents, weights
}

ASSIGNED {
    events
    selfevents
    weights
}

INITIAL {
    events = 0
    selfevents = 0
    weights = 0
}

NET_RECEIVE(w) {
    if (flag == 0) {
        events = events + 1
        net_send(0.3, 1)
    } else {
        selfevents = selfevents + 1
    }
    weights = 0
    FOR_NETCONS(w2) {
        weights = weights + w2
    }
}
