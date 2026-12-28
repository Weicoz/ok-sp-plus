"""Interruptible retries for automation. A user stop always wins."""
import logging
import os
import time
import traceback
from contextlib import contextmanager
from itertools import count
from time import perf_counter_ns

from replay import Journal

RETRY_DELAY=5.0
RETRY_MAX_ATTEMPTS=5
RETRY_HINT='5 秒后自动继续'

# The diagnostic ring is independent of high-rate battle/selection inputs.
# Never retain an error message, path, task text or account identifier here.
_PAUSES=Journal(limit=120)
_PAUSE_IDS=count(1)
_TASKS=frozenset('entry worker hotel daily patrol quest vine coffee'.split())
_STEPS=frozenset(('deadline overlay monthly_uid retry_uid reward route recovery weekly_overlay '
                  'checkout_wait checkout_path menu sprint_timeout enter_wait start approach tab '
                  'phone notice pick card_wait chest_path cursor handoff hotel return bill page '
                  'weekly_receipt training_receipt weekly_return multiplier navigation combat confirm').split())


def pause_events():
    rows=_PAUSES.snapshot()
    # A long wait can outlive the original record at ring rollover.
    visible={r['pause_id'] for r in rows if r['phase']=='paused'}
    return [r for r in rows if r['pause_id'] in visible]


class PauseBackoff:
    """Soft pauses stay inside the running task. Never replay an old action."""
    def __init__(self):
        self._pending=None
        self.reset()

    def reset(self):
        self.interrupt()
        self.key=None
        self.count=0
        self.last=None

    def next(self,key,now=None,*,task=None):
        self.interrupt()
        now=time.monotonic() if now is None else now
        if self.key!=key or self.last is None or not 0<=now-self.last<120:
            self.count=0
        self.last=now
        self.key=key
        self.count+=1
        delay=(3.,5.,8.)[min(2,self.count-1)]
        if type(task) is str and task in _TASKS:
            fields=dict(pause_id=next(_PAUSE_IDS),task=task,
                        step=key if type(key) is str and key in _STEPS else 'observation',
                        attempt=self.count,delay_ms=int(delay*1000))
            self._pending=fields,perf_counter_ns()
            _PAUSES.add('auto_retry',phase='paused',elapsed_ms=0,**fields)
        return delay

    def _finish(self,phase):
        pending,self._pending=self._pending,None
        if pending:
            fields,start=pending
            elapsed=min(3600000,max(0,(perf_counter_ns()-start)//1000000))
            _PAUSES.add('auto_retry',phase=phase,elapsed_ms=elapsed,**fields)

    def interrupt(self):
        self._finish('interrupted')

    def recheck(self):
        """The caller can now read a fresh frame. No assertion of success."""
        self._finish('recheck')

    @contextmanager
    def waiting(self):
        try:
            yield
        except BaseException:
            self.interrupt()
            raise
        else:
            self.recheck()

    def describe(self,label,delay,reason):
        # A controller can suppress more taps without ending the job.
        # Do not display its old terminal instruction as the task status.
        reason=str(reason).removeprefix(label+' · ')
        reason=reason.replace('，已暂停，请手动检查','，只核对后续页面')
        reason=reason.replace('，已停止操作','').replace('，已停止，未结算','，未结算')
        reason=reason.replace('，请手动过门','，重新找门，不再续订')
        reason=reason.replace('，请手动对准','，重新定位').replace('，请手动靠近','，重新定位')
        return f'{label}暂时卡住 · {delay:g} 秒后自动继续并重新识别 · 第 {self.count} 次 · {reason}'


def recoverable(exc,stop=None):
    """Keep explicit aborts, permission failures and programming errors separate."""
    return (should_retry(exc,stop) and not isinstance(exc,(PermissionError,RetryExhausted))
            and (isinstance(exc,(RuntimeError,TimeoutError)) or getattr(exc,'final',None) is False))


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
    final=True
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
                   max_attempts=RETRY_MAX_ATTEMPTS,recover_stalls=False):
    """Run task() until it returns normally.

    On a retryable exception notify the user, wait `delay` seconds (interruptible
    by stop) and run the task again. Non-retryable errors and a stop request are
    re-raised to the caller so intentional cancellation stays immediate.
    """
    budget=RetryBudget(max_attempts)
    pauses=PauseBackoff()
    while True:
        try:
            return task()
        except BaseException as exc:
            if not should_retry(exc,stop):raise
            if recover_stalls and recoverable(exc,stop):
                seconds=pauses.next(failure_site(exc) or type(exc),task='entry')
                msg=pauses.describe(label,seconds,failure_reason(exc))
                logging.warning('%s',msg)
                if notify:notify(msg)
                if not wait_for_retry(stop,seconds) or stop is not None and stop.is_set():
                    pauses.interrupt()
                    raise
                pauses.recheck()
                if on_retry:on_retry()
                continue
            if not budget.fail(exc):
                msg=retry_exhausted_message(label,budget.failures,exc)
                logging.error('%s；失败原因：%s；同一位置连续 %d 次',msg,
                              failure_reason(exc),budget.same_site)
                raise RetryExhausted(label,budget.failures,exc) from exc
            logging.exception('%s出错，%.0f 秒后自动继续',label,delay)
            if notify:notify(retry_message(exc,label,delay))
            if not wait_for_retry(stop,delay):raise
            if on_retry:on_retry()
