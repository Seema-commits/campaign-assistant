"""The Admin page, opened at /admin in the same app (http://localhost:8501/admin).

It is not linked from the marketer's screens. It only reads the log files and shows totals and one row
per run, never draft text. It does not import campaign.py, so it never loads the .env file or calls Claude.
Passcode required: set ADMIN_PASSCODE (environment variable, or Streamlit Cloud Secrets). Without it the page stays locked.
"""
import hmac
import os

import streamlit as st

from admin_page import page_admin

st.markdown(
    """
    <style>
    .stApp { background: linear-gradient(135deg, #f1faf7 0%, #fafdfc 50%, #f1f7fc 100%); }
    header[data-testid="stHeader"], header { background: transparent !important; }
    .block-container {
        background: #ffffff; border: 1px solid #e3efeb; border-radius: 26px;
        padding: 2rem 2.5rem 2.5rem; margin: 1rem auto 2rem; max-width: 1280px;
        box-shadow: 0 2px 14px rgba(15, 118, 110, 0.06);
    }
    h1 { font-size: 1.75rem !important; margin-top: 0 !important; padding-top: 0 !important; }
    [class*="st-key-card"] {
        background: #f9fcfb; border: 1px solid #e1eeea !important;
        border-radius: 20px !important; padding: 1.1rem 1.4rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("Admin")
st.caption("For the team that runs the assistant. Not linked from the marketer's screens. [← Back to the assistant](/)")

# Hosted version: the Admin page is locked unless a passcode is set.
# On Streamlit Cloud, add  ADMIN_PASSCODE = "your passcode"  under the app's Secrets.
passcode = os.environ.get("ADMIN_PASSCODE", "")
if not passcode:
    st.warning("Admin is locked: no passcode has been configured for this app.")
    st.stop()
entered = st.text_input("Admin passcode", type="password")
if not hmac.compare_digest(entered.encode("utf-8"), passcode.encode("utf-8")):
    st.info("Enter the admin passcode to continue.")
    st.stop()

page_admin()
