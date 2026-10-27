import streamlit as st

st.set_page_config(page_title="PBRA", layout="wide")

st.title("PBRA: net-zero energy estimate")
st.write(
    "Estimates a house's annual energy use, on-site production and net-zero balance "
    "from a few inputs. Anything you leave blank uses a documented default."
)

st.subheader("How to use it")
st.markdown(
    """
1. **Inputs**: enter the five required fields (or load the test house), open any
   section to override a default, then press **Run**.
2. **Results**: net-zero balance, consumption by fuel, production, the heat-loss
   breakdown and a heating-system comparison.
3. **Assumptions**: every value the engine used, where it came from, and the
   tool's stated limits.
4. **Compare**: change an input, run again, and see what moved.
"""
)

st.subheader("Scope")
st.markdown(
    """
- **Calgary only**: locations must be within 50 km of the Calgary International Airport weather station.
- **Single-detached houses** with a full basement.
- **Annual method**: heating degree-days (HDD18) and CWEC typical-year weather; no cooling, no monthly results.
"""
)
