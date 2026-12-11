def _start_splash():
    # Before anything heavy is imported: the imports below are most of the
    # startup time, so the splash has to be up first to cover them.
    try:
        from server16_py.splash import SplashScreen, enable_dpi_awareness, set_app_user_model_id

        enable_dpi_awareness()
        set_app_user_model_id()
        return SplashScreen()
    except Exception:
        return None


def _close_bootloader_splash():
    # In the onefile exe, PyInstaller's bootloader shows a static image while
    # it unpacks (see Server16Python.spec). Closed only now, once the live
    # splash is already on screen over it, so the two overlap with no gap.
    # The module doesn't exist outside such a build.
    try:
        import pyi_splash

        pyi_splash.close()
    except Exception:
        pass


def _claim_single_instance():
    # Before the splash: a second launch for the same folder hands over to the
    # running copy (window to the front) and exits without showing anything.
    # Kept referenced for the whole run; Windows releases it at exit.
    try:
        from server16_py.single_instance import claim_or_hand_over

        return claim_or_hand_over()
    except Exception:
        return True  # the check itself failed: never block startup over it


def _run_rx3_viewer_if_asked():
    # The 3D preview window (server16_py/rx3_viewer.py) is this same program
    # started again with --rx3-viewer (see rx3_preview.launch): it must not take
    # the single-instance lock nor show the splash, so it is handled first.
    import sys

    if "--rx3-viewer" not in sys.argv[1:]:
        return
    _close_bootloader_splash()
    from server16_py.rx3_viewer import main as viewer_main

    args = sys.argv[sys.argv.index("--rx3-viewer") + 1:]
    raise SystemExit(viewer_main(args))


if __name__ == "__main__":
    _run_rx3_viewer_if_asked()
    _instance_lock = _claim_single_instance()
    if _instance_lock is None:
        _close_bootloader_splash()
        raise SystemExit(0)
    splash = _start_splash()
    _close_bootloader_splash()
    try:
        from server16_py.app import main

        main(splash=splash)
    except BaseException:
        if splash is not None:
            splash.close()
        raise
