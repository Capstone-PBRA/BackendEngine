"""Overview: what the tool does and where to start."""
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import eyebrow  # noqa: E402

eyebrow("Calgary · single-detached homes")
st.title("How close is your home to net zero?")
st.html(
    '<p class="lead">Enter a few facts about a house and get its annual energy use, what its roof '
    "could generate, and the balance between the two. Anything you leave blank uses a documented "
    "default, and every assumption is listed with its source.</p>"
)

with st.container(horizontal=True, gap="small"):
    start = st.button("Start an estimate", type="primary", icon=":material/arrow_forward:", width="content")
    demo = st.button("Try the test house", icon=":material/science:", width="content",
                     help="The post-retrofit EnerGuide house used to validate the engine")
if start:
    st.switch_page("views/1_Inputs.py")
if demo:
    st.session_state["_load_test_house"] = True
    st.switch_page("views/1_Inputs.py")

st.write("")
st.subheader("How it works")
steps = [
    (":material/tune:", "1 · Inputs", "Five required fields: location, floor area, floors and orientation. "
     "Open any section to override a default.", "views/1_Inputs.py"),
    (":material/insights:", "2 · Results", "How far the house is from net zero, at a glance. Details has both "
     "net-zero views, every figure, where heat is lost and a heating-system comparison.", "views/2_Results.py"),
    (":material/fact_check:", "3 · Assumptions", "Every value the engine used, whether you entered it or it "
     "came from a standard or a project default.", "views/3_Assumptions.py"),
    (":material/compare_arrows:", "4 · Compare", "Pin a baseline, change an input, and see whether each "
     "figure got better or worse.",
     "views/4_Compare.py"),
]
for row in (steps[:2], steps[2:]):
    for col, (icon, title, text, target) in zip(st.columns(2), row):
        with col.container(border=True, height="stretch"):
            st.markdown(f"**{icon} {title}**")
            st.caption(text)
            st.page_link(target, label="Open", icon=":material/chevron_right:")

st.write("")
st.subheader("Scope")
scope = [
    (":material/location_on:", "Calgary only", "Within 50 km of the Calgary International Airport weather station."),
    (":material/house:", "Single-detached", "One house type, with a full basement."),
    (":material/calendar_month:", "Annual method", "Heating degree-days and a typical weather year; no cooling or monthly results."),
]
for col, (icon, title, text) in zip(st.columns(3), scope):
    with col.container(border=True, height="stretch"):
        st.markdown(f"**{icon} {title}**")
        st.caption(text)
