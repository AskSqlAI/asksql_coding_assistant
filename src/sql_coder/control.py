import threading
from .core.sql_coder_engine import CoderCancelled


class CancellationToken:
    def __init__(self, workspace, run_id):
        self.workspace,self.run_id=workspace,run_id
        self.cancelled=threading.Event()
        self.closed=threading.Event()
        self.callbacks=[]
        self.mutex=threading.Lock()
        self.error=None

    def __enter__(self):
        self.thread=threading.Thread(target=self.watch,daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.closed.set()
        self.thread.join()

    def watch(self):
        try:
            while not self.closed.wait(0.2):
                run=self.workspace.get("run",self.run_id)
                if run.get("cancel_requested"):
                    self.cancelled.set()
                    with self.mutex:
                        for callback in self.callbacks:
                            callback()
                    return
        except Exception as error:
            # A control-path failure must fail the owner, not disable cancellation silently.
            self.error=error

    def is_cancelled(self):
        return self.cancelled.is_set()

    def check(self):
        if self.error:
            raise self.error
        if self.cancelled.is_set():
            raise CoderCancelled("Run cancelled")

    def register(self, callback):
        with self.mutex:
            self.callbacks.append(callback)
        self.check()

    def unregister(self, callback):
        with self.mutex:
            self.callbacks.remove(callback)
