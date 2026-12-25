import commands2
import wpilib


class Robot(wpilib.TimedRobot):
    ticks = 0

    def robot_periodic(self):
        commands2.CommandScheduler.get_instance().run()

    def simulation_periodic(self):
        self.ticks += 1
