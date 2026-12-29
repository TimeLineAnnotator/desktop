import os
import shutil
import sys
from contextlib import suppress

import pytest
from PySide6.QtCore import QSettings

from tilia.settings import SettingsManager
from tilia.ui.enums import ScrollType
from tilia.ui.windows.settings import get_value_for_widget, get_widget_for_value

if sys.platform == "win32":
    import winreg

EDITED_VALUES = {
    ("general", "auto-scroll"): ScrollType.BY_PAGE,
    ("general", "window_width"): 1200,
    ("auto-save", "max_stored_files"): 0,
    ("media_metadata", "default_fields"): [],
    ("hierarchy_timeline", "default_colors"): ["#ff0000"],
    ("general", "prioritise_performance"): False,
    ("hierarchy_timeline", "merge_separator"): "",
}

AUTO_SCROLL_KEY = "editable/general/auto-scroll"

# What a run leaves in an INI file when Qt flushes a pickled enum after the
# interpreter has shut down (#711). Older PySide versions name the type
# PyObject.
EMPTY_PICKLES = {
    "PyObject": r"@Variant(\0\0\0\x7f\0\0\0\tPyObject\0)",
    "PyObjectWrapper": r"@Variant(\0\0\0\x7f\0\0\0\x18PySide::PyObjectWrapper\0)",
}


class Store:
    """A settings store that can be "restarted".

    "native" is the system's own store: the registry on Windows, a plist on
    macOS, an INI file on Linux. Each process has its own, named after its
    process id, so that test workers, and test runs at the same time, don't
    empty each other's store between a write and its read-back; cleanup()
    empties it and removes it. "ini" is an INI file on every system, so that
    Linux's format is tested everywhere. Qt caches INI files per process, and
    reading back a file this process wrote gives typed values, as if TiLiA had
    never closed; restarting copies the file to a new path, which Qt reads from
    disk, as a new process would.
    """

    organisation = "TiLiATests"

    def __init__(self, fmt: str, tmp_path):
        self.fmt = fmt
        self.tmp_path = tmp_path
        self.generation = 0
        self.cleanup()

    def qsettings(self) -> QSettings:
        if self.fmt == "ini":
            return QSettings(
                str(self.tmp_path / f"settings-{self.generation}.ini"),
                QSettings.Format.IniFormat,
            )
        return QSettings(self.organisation, self.application())

    @staticmethod
    def application() -> str:
        return f"SettingsTest-{os.getpid()}"

    def restart(self, settings: QSettings) -> QSettings:
        settings.sync()
        if self.fmt == "ini":
            old = self.tmp_path / f"settings-{self.generation}.ini"
            self.generation += 1
            shutil.copy(old, self.tmp_path / f"settings-{self.generation}.ini")
        return self.qsettings()

    def cleanup(self):
        if self.fmt == "native":
            settings = self.qsettings()
            settings.remove("")
            settings.sync()
            location = settings.fileName()
            del settings
            remove_emptied_store(location)


def check_is_a_test_store(location: str) -> None:
    """Refuse a `location` that isn't this process's test store, before
    anything is removed: TiLiA's own settings are in the same kind of store."""
    application = Store.application()
    if sys.platform == "win32":
        key = ["", "HKEY_CURRENT_USER", "Software", Store.organisation, application]
        assert location.split("\\") == key, location
    elif sys.platform == "darwin":
        plist = f"com.{Store.organisation.lower()}.{application}.plist"
        assert location.endswith(f"/Library/Preferences/{plist}"), location
    else:
        assert os.path.basename(location) == f"{application}.conf", location
        folder = os.path.dirname(location)
        assert os.path.basename(folder) == Store.organisation, location


def remove_emptied_store(location: str) -> None:
    """Remove what an emptied native store leaves behind. `location` is its
    QSettings.fileName(), and must name this process's test store. On Windows,
    Qt deletes the store's key when the QSettings object that emptied it goes,
    and the organisation's key stays; on macOS and Linux, the file stays. The
    organisation's key, or Linux's folder, is removed only when no other
    process's store is in it. macOS keeps every application's plist in one
    folder."""
    check_is_a_test_store(location)
    if sys.platform == "win32":
        with suppress(OSError):  # refused while another store is in it
            winreg.DeleteKey(
                winreg.HKEY_CURRENT_USER, f"Software\\{Store.organisation}"
            )
        return
    with suppress(FileNotFoundError):
        os.remove(location)
    if sys.platform != "darwin":
        with suppress(OSError):  # refused while another store is in it
            os.rmdir(os.path.dirname(location))


def left_behind(location: str) -> list[str]:
    """What exists of the native store at `location`, its fileName(): the
    store, and its organisation's key or (on Linux) folder."""
    if sys.platform == "win32":
        key = location.lstrip("\\").partition("\\")[2]
        found = []
        for name in (key, key.rpartition("\\")[0]):
            with suppress(FileNotFoundError):
                winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, name))
                found.append(name)
        return found
    places = [location]
    if sys.platform != "darwin":
        places.append(os.path.dirname(location))
    return [place for place in places if os.path.exists(place)]


@pytest.fixture(params=["ini", "native"])
def store(request, tmp_path):
    store_ = Store(request.param, tmp_path)
    yield store_
    store_.cleanup()


class TestNativeStore:
    @pytest.mark.parametrize("store", ["native"], indirect=True)
    def test_is_this_processs_own(self, store):
        assert store.qsettings().applicationName().endswith(f"-{os.getpid()}")

    def test_cleanup_leaves_nothing_behind(self, tmp_path, monkeypatch):
        # An organisation of its own, so that no other store is in it.
        monkeypatch.setattr(Store, "organisation", f"TiLiATests-{os.getpid()}")
        store = Store("native", tmp_path)
        qsettings = store.qsettings()
        qsettings.setValue("editable/general/window_width", 1200)
        qsettings.sync()
        location = qsettings.fileName()
        del qsettings
        if sys.platform != "darwin":  # macOS may write its plist only later
            assert left_behind(location)

        store.cleanup()

        assert left_behind(location) == []

    def test_cleanup_removes_only_a_test_store(self, tmp_path):
        # TiLiA's own settings are in the same kind of store.
        if sys.platform == "win32":
            location = (
                f"\\HKEY_CURRENT_USER\\Software\\NoSuchTiLiA-{os.getpid()}\\TiLiA"
            )
        else:
            folder = tmp_path / "TiLiA"
            folder.mkdir()
            (folder / "TiLiA.conf").write_text("")
            location = str(folder / "TiLiA.conf")

        with pytest.raises(AssertionError):
            remove_emptied_store(location)

        if sys.platform != "win32":
            assert os.path.exists(location)


class TestRestart:
    def test_edited_values_survive_a_restart(self, store):
        qsettings = store.qsettings()
        manager = SettingsManager(qsettings)
        for (group, name), value in EDITED_VALUES.items():
            manager.set(group, name, value)

        restarted = SettingsManager(store.restart(qsettings))

        for (group, name), value in EDITED_VALUES.items():
            assert restarted.get(group, name) == value, f"{group}.{name}"

    def test_defaults_on_first_start(self, store):
        manager = SettingsManager(store.qsettings())
        assert manager.get("general", "window_width") == 800
        assert manager.get("general", "prioritise_performance") is True
        assert manager.get("media_metadata", "default_fields")[0] == "composer"

    def test_defaults_survive_a_restart(self, store):
        qsettings = store.qsettings()
        SettingsManager(qsettings)
        restarted = SettingsManager(store.restart(qsettings))
        assert restarted.get("general", "window_width") == 800
        assert restarted.get("general", "prioritise_performance") is True
        assert restarted.get("hierarchy_timeline", "default_colors") == (
            SettingsManager.DEFAULT_SETTINGS["hierarchy_timeline"]["default_colors"]
        )


class TestUnreadableValues:
    def test_falls_back_to_default_without_overwriting(self, store):
        qsettings = store.qsettings()
        qsettings.setValue("editable/general/window_width", "wide")

        manager = SettingsManager(qsettings)

        assert manager.get("general", "window_width") == 800
        assert qsettings.value("editable/general/window_width") == "wide"


class TestVersion:
    def test_version_is_written(self, store):
        qsettings = store.qsettings()
        SettingsManager(qsettings)
        assert int(qsettings.value(SettingsManager.VERSION_KEY)) == (
            SettingsManager.VERSION
        )

    def test_older_settings_are_migrated(self, store, monkeypatch):
        def rename_width(qsettings: QSettings) -> None:
            qsettings.setValue(
                "editable/general/window_width",
                qsettings.value("editable/general/old_width"),
            )
            qsettings.remove("editable/general/old_width")

        monkeypatch.setattr(SettingsManager, "VERSION", 2)
        monkeypatch.setattr(SettingsManager, "MIGRATIONS", {1: rename_width})
        qsettings = store.qsettings()
        qsettings.setValue(SettingsManager.VERSION_KEY, 1)
        qsettings.setValue("editable/general/old_width", 1234)

        manager = SettingsManager(qsettings)

        assert manager.get("general", "window_width") == 1234
        assert not qsettings.contains("editable/general/old_width")
        assert int(qsettings.value(SettingsManager.VERSION_KEY)) == 2

    def test_newer_settings_are_left_alone(self, store):
        qsettings = store.qsettings()
        newer = SettingsManager.VERSION + 1
        qsettings.setValue(SettingsManager.VERSION_KEY, newer)
        qsettings.setValue("editable/general/from_a_newer_version", "kept")

        SettingsManager(qsettings)

        assert int(qsettings.value(SettingsManager.VERSION_KEY)) == newer
        assert qsettings.value("editable/general/from_a_newer_version") == "kept"


class TestEnums:
    def test_the_default_is_stored_by_name(self, store):
        qsettings = store.qsettings()
        SettingsManager(qsettings)
        assert store.restart(qsettings).value(AUTO_SCROLL_KEY) == "OFF"

    def test_a_choice_is_stored_by_name(self, store):
        qsettings = store.qsettings()
        SettingsManager(qsettings).set("general", "auto-scroll", ScrollType.BY_PAGE)
        assert store.restart(qsettings).value(AUTO_SCROLL_KEY) == "BY_PAGE"

    def test_a_pickled_choice_is_kept_and_stored_by_name(self, store):
        # TiLiA 0.7.1 pickled enums and didn't version its settings.
        qsettings = store.qsettings()
        qsettings.setValue(AUTO_SCROLL_KEY, ScrollType.BY_PAGE)
        restarted = store.restart(qsettings)

        manager = SettingsManager(restarted)

        assert manager.get("general", "auto-scroll") is ScrollType.BY_PAGE
        assert restarted.value(AUTO_SCROLL_KEY) == "BY_PAGE"

    @pytest.mark.parametrize("version", [0, 1, SettingsManager.VERSION])
    @pytest.mark.parametrize("pickle", EMPTY_PICKLES.values(), ids=EMPTY_PICKLES)
    def test_an_empty_pickle_is_replaced_by_the_default(
        self, tmp_path, pickle, version
    ):
        path = tmp_path / "settings.ini"
        path.write_text(
            f"[editable]\ngeneral\\auto-scroll={pickle}\n\n"
            f"[meta]\nsettings_version={version}\n"
        )

        qsettings = QSettings(str(path), QSettings.Format.IniFormat)

        manager = SettingsManager(qsettings)

        assert manager.get("general", "auto-scroll") is ScrollType.OFF
        assert qsettings.value(AUTO_SCROLL_KEY) == "OFF"


class TestResetToDefault:
    def test_resets_edited_values(self, store):
        qsettings = store.qsettings()
        manager = SettingsManager(qsettings)
        manager.set("general", "window_width", 1200)

        manager.reset_to_default()

        assert manager.get("general", "window_width") == 800
        assert int(qsettings.value("editable/general/window_width")) == 800

    def test_writes_defaults_in_their_own_group(self, store):
        qsettings = store.qsettings()
        manager = SettingsManager(qsettings)

        manager.reset_to_default()

        assert not any(
            key.startswith("editable/editable/") for key in qsettings.allKeys()
        )

    def test_keeps_the_version(self, store):
        qsettings = store.qsettings()
        manager = SettingsManager(qsettings)

        manager.reset_to_default()

        assert qsettings.contains(SettingsManager.VERSION_KEY)


class TestSettingsWindow:
    @pytest.mark.parametrize("value", [[], [""]])
    def test_shows_an_empty_list(self, value):
        widget = get_widget_for_value(None, value)
        assert get_value_for_widget(widget) == []
