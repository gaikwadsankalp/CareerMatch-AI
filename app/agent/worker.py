"""A dedicated spawn worker owns blocking DB/encoder or HTTP operations; the parent owns time."""

import multiprocessing
from queue import Empty, Queue
from threading import Thread
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError

from app.agent.llm_client import AgentError
from app.observability import request_id


def _serve(pipe, factory, correlation):
    token = request_id.set(correlation)
    try:
        service = factory()
        while True:
            try:
                method, args = pipe.recv()
            except EOFError:
                break
            try:
                # Only the parent supplies internal operation names. Tool names stay in arguments.
                result = getattr(service, method)(*args)
                pipe.send((True, result))
            except AgentError as exc:
                pipe.send((False, str(exc)))
            except SQLAlchemyError:
                pipe.send((False, "database_failure"))
            except Exception:
                pipe.send((False, "operation_failed"))
    except (BrokenPipeError, EOFError):
        pass
    except Exception:
        # Initialization can fail before the first message. Expose only a fixed category.
        try:
            pipe.send((False, "worker_unavailable"))
        except OSError:
            pass
    finally:
        request_id.reset(token)
        pipe.close()


class Worker:
    def __init__(self, factory):
        ctx = multiprocessing.get_context("spawn")
        self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(
            target=_serve, args=(child, factory, request_id.get()), daemon=True
        )
        self.process.start()
        child.close()

    def call(self, method, args, deadline, timeout_code):
        left = deadline - monotonic()
        if left <= 0:
            raise AgentError(timeout_code)
        response = Queue(maxsize=1)

        def exchange():
            try:
                self.pipe.send((method, args))
                response.put(self.pipe.recv())
            except (EOFError, OSError, ValueError):
                response.put((False, "worker_unavailable"))

        # The entire pipe exchange, including large writes and partial reads, shares the deadline.
        Thread(target=exchange, daemon=True).start()
        try:
            ok, value = response.get(timeout=max(0, deadline - monotonic()))
        except Empty:
            self.close()
            raise AgentError(timeout_code) from None
        if not ok:
            raise AgentError(value)
        return value

    def close(self, *, grace=0.0):
        self.pipe.close()
        if grace > 0:
            # EOF lets an idle MiniLM worker release its native resources normally.
            self.process.join(timeout=grace)
        if self.process.is_alive():
            self.process.kill()
        self.process.join(timeout=0.25)
