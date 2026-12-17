from tests.ui.timelines.interact import click_timeline_ui_element_body
from tilia.ui import commands


def click_beat_ui(beat_ui, button="left", modifier=None, double=False):
    click_timeline_ui_element_body(beat_ui, button, modifier, double)


def set_measure_number(beat_tlui, beat_index, number):
    """Number the measure holding the beat at `beat_index`, as a user would:
    select the beat, run the command, deselect."""
    beat_tlui.deselect_all_elements()
    beat_tlui.select_element(beat_tlui[beat_index])
    commands.execute("timeline.beat.set_measure_number", number=number)
    beat_tlui.deselect_all_elements()
