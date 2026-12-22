"""Shared retry-after-error policy for OK-SP automation loops.

Ordinary runtime errors are reported, then the task continues after five
seconds. Intentional stops carry a structured AbortRequested.final flag (no
message-text guessing) and are never retried.
"""
import logging
import os
import time
import traceback

RETRY_DELAY=5.0
RETRY_MAX_ATTEMPTS=5
RETRY_HINT='5 秒后自动继续'


def should_retry(exc,stop=None):
    if isinstance(exc,(KeyboardInterrupt,SystemExit)):return False
    if stop is not None:
        try:
            if stop.is_set():return False
        except Exception:pass
    final=getattr(exc,'final',None)
    if final is not None:return not bool(final)
    # Legacy AbortRequested objects (or a spoofed class name) without the
    # structured flag are treated as final; retryable interrupts tag False.
    if type(exc).__name__=='AbortRequested':return False
    return True


def retry_message(exc,label='任务',delay=RETRY_DELAY):
    text=str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    return f'{label}出错 · {text[:90]} · {delay:g} 秒后自动继续'


def failure_site(exc):
    """Return file:line function for the failing frame, for logs/notifications."""
    try:
        frames=traceback.extract_tb(exc.__traceback__)
        if frames:
            frame=frames[-1]
            return f'{os.path.basename(frame.filename)}:{frame.lineno} {frame.name}'
    except Exception:
        pass
    return ''


def failure_reason(exc):
    text=str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    site=failure_site(exc)
    return f'{text[:90]} [{site}]' if site else text[:90]


def is_retry_exhausted_message(text):
    text=str(text or '')
    return '连续重试' in text and '已暂停' in text


def wait_for_retry(stop,delay=RETRY_DELAY):
    """Wait before another attempt; False means a stop was requested."""
    if stop is None:
        time.sleep(delay)
        return True
    return not stop.wait(delay)


def retry_exhausted_message(label,attempts,exc):
    return f'{label}连续重试 {attempts} 次仍失败，已暂停 · {failure_reason(exc)}'


class RetryExhausted(RuntimeError):
    def __init__(self,label,attempts,exc):
        self.label=label; self.attempts=attempts; self.last_error=exc
        super().__init__(retry_exhausted_message(label,attempts,exc))


class RetryBudget:
    """Count consecutive failures; reset if the task has been healthy a while."""
    def __init__(self,max_attempts=RETRY_MAX_ATTEMPTS,reset_after=120.0):
        self.max_attempts=max_attempts
        self.reset_after=reset_after
        self.failures=0
        self.last_error=None
        self.last_failure=0.0
        self.last_site=''
        self.same_site=0

    def fail(self,exc,now=None):
        now=time.monotonic() if now is None else now
        if self.last_failure and now-self.last_failure>=self.reset_after:
            self.failures=0
        self.failures+=1
        self.last_error=exc
        self.last_failure=now
        site=failure_site(exc)
        self.same_site=self.same_site+1 if site and site==self.last_site else 1
        self.last_site=site
        return self.failures<self.max_attempts

    def reset(self):
        self.failures=0
        self.last_error=None
        self.last_failure=0.0
        self.last_site=''
        self.same_site=0


def run_with_retry(task,*,stop=None,label='任务',delay=RETRY_DELAY,notify=None,on_retry=None,
                   max_attempts=RETRY_MAX_ATTEMPTS):
    """Run task() until it returns normally.

    On a retryable exception notify the user, wait `delay` seconds (interruptible
    by stop) and run the task again. Non-retryable errors and a stop request are
    re-raised to the caller so intentional cancellation stays immediate.
    """
    budget=RetryBudget(max_attempts)
    while True:
        try:
            return task()
        except BaseException as exc:
            if not should_retry(exc,stop):raise
            if not budget.fail(exc):
                msg=retry_exhausted_message(label,budget.failures,exc)
                logging.error('%s；失败原因：%s；同一位置连续 %d 次',msg,
                              failure_reason(exc),budget.same_site)
                raise RetryExhausted(label,budget.failures,exc) from exc
            logging.exception('%s出错，%.0f 秒后自动继续',label,delay)
            if notify:notify(retry_message(exc,label,delay))
            if not wait_for_retry(stop,delay):raise
            if on_retry:on_retry()
