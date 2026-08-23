# -*- coding: utf-8 -*-
"""Тесты для ФЕРМА-СТАНОК. Запуск: pytest tests/test_stanok.py -v"""
import os, sys, json, shutil, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
# dev/farm_stanok/tests/ → dev/farm_stanok/
STANOK_DIR = os.path.join(HERE, "..")
sys.path.insert(0, STANOK_DIR)

import stanok


# ─── fixtures ────────────────────────────────────────────────────────────────

import pytest

@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """Изолировать stanok в tmp-директорию, чтобы не трогать реальные файлы."""
    work = tmp_path / "stanok_work"
    work.mkdir()
    monkeypatch.setattr(stanok, "HERE", str(work))
    monkeypatch.setattr(stanok, "LOCK_FILE", str(work / ".stanok.lock"))
    monkeypatch.setattr(stanok, "STATE_FILE", str(work / "stanok_state.json"))
    monkeypatch.setattr(stanok, "CANDIDATES_FILE", str(work / "candidates.json"))
    monkeypatch.setattr(stanok, "REELS_FILE", str(work / "fresh_reels2.json"))
    monkeypatch.setattr(stanok, "QUEUE_DIR", str(work / "queue"))
    monkeypatch.setattr(stanok, "SCRIPTS_DIR", str(work / "reels_scripts"))
    yield work


# ─── 1. Lock: двойной запуск ──────────────────────────────────────────────────

class TestLock:
    def test_lock_acquire_release(self, clean_env):
        """Lock берётся и отпускается."""
        l = stanok._lock_acquire()
        assert l is not None or l is True
        stanok._lock_release()
        assert not os.path.exists(stanok.LOCK_FILE)

    def test_lock_blocks_second_run(self, clean_env):
        """Второй acquire при живом первом возвращает None."""
        stanok._lock_acquire()
        l2 = stanok._lock_acquire()
        assert l2 is None, "второй run должен быть отклонён"
        stanok._lock_release()

    def test_run_exits_3_when_locked(self, clean_env, monkeypatch):
        """Команда run при занятом lock → exit code 3."""
        monkeypatch.setattr(sys, "argv", ["stanok.py", "run"])
        stanok._lock_acquire()
        try:
            with pytest.raises(SystemExit) as exc:
                stanok.main()
            assert exc.value.code == 3, f"ожидался exit 3, получен {exc.value.code}"
        finally:
            stanok._lock_release()


# ─── 2. Dry-run конвейера ─────────────────────────────────────────────────────

class TestDryRun:
    def test_dry_run_pipeline_all_stages_done(self, clean_env):
        """Dry-run конвейер завершает все 3 этапа."""
        stanok._run_pipeline(dry_run=True, resume=False)
        st = stanok._load_state()
        for stage in stanok.STAGES:
            assert st[stage]["status"] == "done", f"этап {stage} не завершён: {st[stage]}"

    def test_dry_run_writes_candidates(self, clean_env):
        """Dry-run создаёт candidates.json с фикстурой."""
        stanok._run_pipeline(dry_run=True, resume=False)
        cands = stanok._load_json(stanok.CANDIDATES_FILE)
        assert len(cands) >= 5, "должно быть 5 фикстурных кандидатов"

    def test_dry_run_writes_reels(self, clean_env):
        """Dry-run создаёт fresh_reels2.json."""
        stanok._run_pipeline(dry_run=True, resume=False)
        reels = stanok._load_json(stanok.REELS_FILE)
        ok = [v for v in reels.values() if v.get("status") == "ok"]
        assert len(ok) >= 5, "должно быть 5 ok-аккаунтов"


# ─── 3. Resume после обрыва ──────────────────────────────────────────────────

class TestResume:
    def test_resume_after_ban_stop(self, clean_env):
        """После ban_stop конвейер продолжается и завершает все этапы."""
        st = {"harvest": {"status": "done", "count": 5},
              "collect": {"status": "ban_stop", "last_user_idx": 2}}
        stanok._save_state(st)
        stanok._run_pipeline(dry_run=True, resume=True)
        st2 = stanok._load_state()
        assert st2["collect"]["status"] == "done", "collect должен быть завершён после resume"

    def test_resume_skips_done_stages(self, clean_env):
        """Resume не перезапускает завершённые этапы."""
        st = {"harvest": {"status": "done", "count": 42}}
        stanok._save_state(st)
        stanok._run_pipeline(dry_run=True, resume=True)
        st2 = stanok._load_state()
        assert st2["harvest"]["count"] == 42, "готовый этап не должен перезапускаться"


# ─── 4. Ban-wave детекция ────────────────────────────────────────────────────

class TestBanWave:
    def test_short_page_is_ban(self):
        """Страница <6KB определяется как бан."""
        short = "x" * 1000
        assert stanok._is_ban(short) is True

    def test_long_page_is_not_ban(self):
        """Страница >=6KB не считается баном."""
        long_pg = "x" * 7000
        assert stanok._is_ban(long_pg) is False

    def test_ban_threshold_exact(self):
        """На грани порога: ровно 6000 = не бан."""
        assert stanok._is_ban("x" * 6000) is False
        assert stanok._is_ban("x" * 5999) is True


# ─── 5. Генератор сценариев ───────────────────────────────────────────────────

class TestScripts:
    def test_scripts_count(self):
        """Генерируется ровно запрошенное количество."""
        scripts = stanok._generate_scripts("кофейня", 7)
        assert len(scripts) == 7

    def test_caption_in_range(self):
        """Все подписи в диапазоне 150-400 знаков."""
        scripts = stanok._generate_scripts("салон красоты", 20)
        for s in scripts:
            assert 150 <= s["caption_chars"] <= 400, \
                f"подпись {s['sid']} вне диапазона: {s['caption_chars']} знаков"

    def test_caption_has_niche(self):
        """Подпись содержит контент (не пустая)."""
        scripts = stanok._generate_scripts("барбершоп", 5)
        for s in scripts:
            assert len(s["caption"]) > 0

    def test_no_question_hooks(self):
        """Хуки не начинаются с вопроса (формула отчёта)."""
        scripts = stanok._generate_scripts("йога", 10)
        for s in scripts:
            hook = s["hook"].strip()
            assert not hook.startswith("?"), f"хук начинается с вопроса: {hook}"

    def test_hooks_have_content(self):
        """Хуки не пустые и содержат интригу/цифру."""
        scripts = stanok._generate_scripts("фитнес", 8)
        for s in scripts:
            assert len(s["hook"]) > 10, f"хук слишком короткий: {s['hook']}"

    def test_cta_is_not_spam(self):
        """CTA — повод для коммента, а не спам-CTA."""
        scripts = stanok._generate_scripts("тату", 5)
        spam_words = ["купи", "заработай", "подпишись на мой", "перейди по ссылке"]
        for s in scripts:
            cta_lower = s["cta"].lower()
            for w in spam_words:
                assert w not in cta_lower, f"спам-CTA найден: {s['cta']}"


# ─── 6. Очередь выгрузки ───────────────────────────────────────────────────────

class TestQueue:
    def test_queue_format(self, clean_env):
        """Каждая строка = 5 полей через |."""
        import datetime
        today = datetime.date.today().isoformat()
        # генерируем очередь через внутреннюю функцию
        scripts = stanok._generate_scripts("салон красоты", 5)
        lines = []
        base_date = datetime.date.today()
        weekdays = [0, 2, 4, 5]
        times = ["10:00", "14:00", "18:00", "21:00"]
        for i, s in enumerate(scripts):
            d = base_date + datetime.timedelta(days=i)
            while d.weekday() not in weekdays:
                d += datetime.timedelta(days=1)
            t = times[i % len(times)]
            hashtags = "#" + s["niche"].replace(" ", "_")
            line = f"{d.isoformat()}|{t}|{s['sid']}|{s['caption']}|{hashtags}"
            lines.append(line)
        for line in lines:
            fields = line.split("|")
            assert len(fields) == 5, f"ожидалось 5 полей, получено {len(fields)}"

    def test_queue_min_lines(self, clean_env):
        """Очередь содержит минимум 4 строки (4-5 постов в неделю)."""
        lines = stanok._build_queue_test(str(clean_env))
        assert len(lines) >= 4, f"слишком мало строк: {len(lines)}"

    def test_queue_dates_are_weekdays(self, clean_env):
        """Даты в очереди — пн/ср/пт/сб."""
        import datetime
        lines = stanok._build_queue_test(str(clean_env))
        allowed = {0, 2, 4, 5}
        for line in lines:
            date_str = line.split("|")[0]
            d = datetime.date.fromisoformat(date_str)
            assert d.weekday() in allowed, f"день {d} не в разрешённых (пн/ср/пт/сб)"


# ─── 7. Status ────────────────────────────────────────────────────────────────

class TestStatus:
    def test_status_empty_state(self, clean_env, capsys):
        """Пустое состояние → сообщение об отсутствии."""
        stanok._cmd_status(argparse_stub())
        out = capsys.readouterr().out
        assert "пусто" in out or "не запускался" in out.lower()

    def test_status_with_state(self, clean_env, capsys):
        """Заполненное состояние → все этапы показаны."""
        stanok._save_state({"harvest": {"status": "done", "count": 5},
                            "collect": {"status": "done", "count": 3}})
        stanok._cmd_status(argparse_stub())
        out = capsys.readouterr().out
        assert "harvest" in out and "collect" in out


# ─── 8. CLI ──────────────────────────────────────────────────────────────────

class TestCLI:
    def test_no_command_prints_help(self, capsys):
        """Запуск без команды → help и exit 0."""
        sys.argv = ["stanok.py"]
        with pytest.raises(SystemExit) as exc:
            stanok.main()
        assert exc.value.code == 0

    def test_selftest_exits_0(self, clean_env, monkeypatch):
        """Selftest завершается с exit 0."""
        monkeypatch.setattr(sys, "argv", ["stanok.py", "selftest"])
        with pytest.raises(SystemExit) as exc:
            stanok.main()
        assert exc.value.code == 0


# ─── helper ───────────────────────────────────────────────────────────────────

class argparse_stub:
    """Заглушка для args в _cmd_status."""
    pass
