from tests.ui.timelines.interact import click_timeline_ui_view
from tilia.ui import commands
from tilia.ui.coords import time_x_converter


def click_beat_ui(beat_ui, button="left", modifier=None, double=False):
    click_timeline_ui_view(
        beat_ui.timeline_ui.view,
        button,
        time_x_converter.get_x_by_time(beat_ui.time),
        beat_ui.height / 2,
        beat_ui.body,
        modifier,
        double,
    )


def set_measure_number(beat_tlui, beat_index, number):
    """Number the measure holding the beat at `beat_index`, as a user would:
    select the beat, run the command, deselect."""
    beat_tlui.deselect_all_elements()
    beat_tlui.select_element(beat_tlui[beat_index])
    commands.execute("timeline.beat.set_measure_number", number=number)
    beat_tlui.deselect_all_elements()
