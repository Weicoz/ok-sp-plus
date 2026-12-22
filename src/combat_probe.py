"""Opt-in, process-only audio observation for headless combat tests."""
from pathlib import Path
from project_paths import ROOT
import threading
import time

from sound_observer import SoundObserver


class CombatProbe:
    def __init__(self, folder, note=print, *, track_levels=False):
        self.observer = SoundObserver(folder=Path(folder), track_levels=track_levels)
        self.note = note
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.thread = None
        self.error = None
        self.next_report = 0.
        self.worker = None

    def _listen(self, pid):
        try:
            from game_loopback import capture
            def feed(pcm, rate):
                self.observer.feed(pcm, rate)
                if len(pcm) and rate >= 16000:
                    self.ready.set()
            capture(pid, self.stop, feed)
            if not self.stop.is_set():
                self.error = '游戏音频流提前结束'
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        finally:
            self.observer.stop()
            self.ready.set()

    def start(self, pid, *, worker=None):
        """Attach only to a dedicated test Worker or Daily before its thread starts."""
        if self.thread is not None:
            raise RuntimeError('每次测试请新建采集器')
        if worker is not None and getattr(worker, 'assists', None) is not None:
            raise RuntimeError('测试已有战斗辅助，请勿覆盖现有角色方案或重复采集')
        self.observer.start(pid)
        self.thread = threading.Thread(target=self._listen, args=(pid,), daemon=True)
        self.thread.start()
        if not self.ready.wait(5) or not self.observer.running:
            self.close()
            raise RuntimeError(self.error or '未收到游戏音频，未开始声音测试')
        try:
            self.tick()
            if worker is not None:
                worker.assists = self
                self.worker = worker
        except Exception:
            self.close()
            raise

    def allow(self, img, move, guard, dodge, *, strip_override=None, repeat=False):
        # Match the GUI's explicit key + caption check. A flash alone is
        # not a training label. This hook cannot request an extra action.
        from combat import defense_prompt
        if not repeat and self.observer.running and defense_prompt(img,strip_override=strip_override)[0] == move:
            self.observer.mark(move)
        return guard if move == 'guard' else dodge if move == 'dodge' else False

    def tick(self):
        now = time.monotonic()
        if now >= self.next_report:
            self.note(self.error or self.observer.summary())
            self.next_report = now + 15

    def close(self):
        if self.worker is not None and self.worker.assists is self:
            self.worker.assists = None
        self.worker = None
        self.stop.set()
        if self.thread:
            self.thread.join(3)
        self.observer.stop()
        if self.error:
            self.note('音频采集异常 · ' + self.error)
        self.note(self.observer.summary())


if __name__ == '__main__':
    # Read-only smoke test. Never starts a task or takes control of input.
    import screen
    h = screen.locate()
    if not h or not screen.is_game(h):
        raise SystemExit('未找到游戏窗口')
    probe = CombatProbe(ROOT/'runtime'/'automation')
    probe.start(screen.game_identity(h)[1])
    try:
        time.sleep(3)
    finally:
        probe.close()
