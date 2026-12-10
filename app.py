"""Entry point of the campaign assistant.

The marketer's app is the default page. The Admin page lives at /admin in the same app
(for example http://localhost:8501/admin). The page menu is hidden, so the marketer's
screen has no link to it.

Start with:  .venv/Scripts/python.exe -m streamlit run app.py
"""
import streamlit as st

st.set_page_config(page_title="Campaign Content Assistant", layout="wide")

pages = [
    st.Page("marketer_page.py", title="Campaign Content Assistant", default=True),
    st.Page("admin_view.py", title="Admin", url_path="admin", visibility="hidden"),
]
st.navigation(pages, position="hidden").run()
