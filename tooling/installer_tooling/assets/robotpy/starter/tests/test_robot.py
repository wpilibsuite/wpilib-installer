def test_robot(control, robot):
    with control.run_robot():
        control.step_timing(seconds=1, autonomous=False, enabled=True)
        assert robot.ticks > 0
