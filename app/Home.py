"""Entry point: `streamlit run app/Home.py`. Registers the pages and the shared style."""
import streamlit as st

from common import apply_style

st.set_page_config(page_title="PBRA", page_icon=":material/energy_savings_leaf:", layout="wide")
apply_style()

pages = {
    "": [st.Page("views/home.py", title="Overview", icon=":material/home:", default=True)],
    "Estimate": [
        st.Page("views/1_Inputs.py", title="Inputs", icon=":material/tune:"),
        st.Page("views/2_Results.py", title="Results", icon=":material/insights:"),
    ],
    "Details": [
        st.Page("views/3_Assumptions.py", title="Assumptions", icon=":material/fact_check:"),
        st.Page("views/4_Compare.py", title="Compare", icon=":material/compare_arrows:"),
    ],
}
st.navigation(pages).run()
