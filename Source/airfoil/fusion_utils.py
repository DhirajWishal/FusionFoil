"""Shared helpers for Fusion entities and event handlers."""


def native(entity):
    return entity.nativeObject or entity


def listen(event, handler_type, callback, handlers):
    class Handler(handler_type):
        def __init__(self):
            super().__init__()

        def notify(self, args):
            callback(args)

    handler = Handler()
    if not event.add(handler):
        raise RuntimeError("Fusion could not attach an airfoil event handler.")
    handlers.append((event, handler))
