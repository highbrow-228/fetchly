def per_window(rate: int, window_seconds: int, *, unit_seconds: int) -> int:
    """How many events fit into one window at `rate` per `unit_seconds`.

    Rounded down, so a window shorter than the unit never lets more through
    than the rate says; at least 1, so a short window does not block
    everything.
    """
    return max(1, rate * window_seconds // unit_seconds)
