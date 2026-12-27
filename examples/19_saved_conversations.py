"""Saved conversations: users reopen what they asked before, also after a restart.

Run:    python examples/19_saved_conversations.py
Open:   http://localhost:8080/?user=ana and http://localhost:8080/?user=ben

1. Ask a question as Ana, then stop the server and start it again.
2. Press "History". Open the conversation and ask something else: it goes on
   where it was, and the older answer shows its date.
3. Look at Ben's page. His history is empty, and stays separate.

history= takes a folder, or a bucket with the same layout:

    GLIMPSE_HISTORY=gs://my-bucket/glimpse python examples/19_saved_conversations.py

which needs pip install "glimpse-ai[gcs]" and Google's default credentials. Copy
the folder to the bucket, and the old conversations are there too.

user= says who is signed in. This demo takes the name from the address, which
anyone can change. In a real app, use your login, such as
user=lambda: app.storage.user.get('username'). See docs/history.md.
"""

import os

from nicegui import ui

import glimpse

STOCK = {
    'ana': [('Berlin', 140), ('Paris', 95), ('Lisbon', 210)],
    'ben': [('Oslo', 60), ('Rome', 180)],
}


@ui.page('/')
def warehouse(user: str = 'ana') -> None:
    name = user if user in STOCK else 'ana'
    ui.label(f'Warehouses of {name.title()}').classes('text-h4')
    ui.table(
        title='Stock',
        columns=[{'name': 'city', 'label': 'City', 'field': 'city'}, {'name': 'units', 'label': 'Units', 'field': 'units'}],
        rows=[{'city': city, 'units': units} for city, units in STOCK[name]],
        row_key='city',
    )
    glimpse.attach(
        history=os.environ.get('GLIMPSE_HISTORY', '.glimpse-history'),
        user=lambda: name,
        keep_days=90,
        suggestions=['Which city has the most units?', 'What is the total of units?'],
    )


ui.run(title='Glimpse saved conversations')
