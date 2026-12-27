# Saved conversations

With `history=`, users can reopen past conversations from any tab or device, and the conversations survive a restart, a redeploy or a move to another server:

```python
glimpse.attach(
    history='gs://my-bucket/glimpse',       # or './glimpse-history'
    user=lambda: app.storage.user.get('username'),
    keep_days=90,
)
```

The panel gets a **History** button. It lists the user's last 50 conversations, titled with their first question. The user can open, continue or delete each one. ![The History list in the panel](images/history.png)

[Example 19](../examples/19_saved_conversations.py) runs without an API key.

It is off by default, because answers hold page data, and saving them makes a new copy of it.

## Who the user is

Glimpse has no login. `user=` returns the id your app already has, and is read once, when the page is built. If your app signs users in or out without loading a page, load one.

- `None` or an empty text saves nothing and shows no History button.
- If the function fails, nothing is saved, and the server log says so.
- Use an id that never changes and is never given to someone else. If it does change, the old conversations stay with the old id.
- **Take it from your login, never from the address or anything else the user can edit.** Whoever controls it can read that user's conversations.

## Where they are kept

| `history=` | Needs |
|---|---|
| A folder, such as `'./glimpse-history'` | Nothing else. It must be on a disk that survives a redeploy |
| A bucket, `'gs://my-bucket/glimpse'` | `pip install "glimpse-ai[gcs]"`, and Google's default credentials |
| `glimpse.FileHistory(location, **options)` | The same, with options for [gcsfs](https://gcsfs.readthedocs.io/), such as `project=` |
| Another [fsspec](https://filesystem-spec.readthedocs.io/) address, such as `s3://` | That system's package. Not tested |
| An object of your own | `list`, `load`, `save` and `delete` methods, plain or async. See `glimpse.HistoryStore` |

Each conversation is one JSON file, at `<hash of the user id>/<conversation id>.json`, in the same layout everywhere. To move, copy the folder. Copy with the original file dates, such as `cp -p`, if you use `keep_days=`.

The hash keeps an id out of file names and bucket listings, and keeps an odd id inside its own folder. It does not make the data anonymous: someone who knows an id can compute its hash.

## What is saved

The questions, the answers, the names of the sources and actions, the path of the page, and the text the model gets as history. Up to 200 questions per conversation.

Not saved: the page snapshot, the inspector's content, images, ratings and Undo.

`redact=` runs on the question, and on the names of sources and actions, before they are written. The answers come from a model that only saw redacted text. The panel still shows the user their own words until they reopen the conversation.

## Opening an old conversation

Each older answer shows its date. Its sources are named but no longer open, because the page has changed since. The model is told that the earlier answers describe the page as it was then, and reads the page again for the next question.

A conversation can be opened on another page than the one it started on. The list shows which one that was.

## Several tabs

If two tabs continue the same conversation, the second one to save goes on as a copy, so neither loses an answer. If both save within the same moment, one version can win.

If a conversation is deleted while another tab shows it, that tab stops saving it, and says so.

## When the store is slow or away

Answers never wait for it. If a save fails or takes longer than 15 seconds, the panel says "This conversation could not be saved." and the server log has the reason. The next answer saves the whole conversation again.

## Deleting

- The user deletes a conversation from the list.
- `keep_days=` deletes conversations that many days after their last answer. Glimpse hides them at once, and removes the files at most once a day, when someone opens a page. If your app may stand still for long, add a lifecycle rule to the bucket too.
- When a user asks to be forgotten, delete everything saved for them:

```python
glimpse.FileHistory('gs://my-bucket/glimpse').delete_all('ana')
```

Backups and old object versions are yours to clean. Google Cloud keeps deleted objects for 7 days by default (soft delete).

## Bucket permissions

Glimpse lists, reads, writes and deletes objects. On Google Cloud, `roles/storage.objectUser` on the bucket covers that. Use a private bucket, with no other use, and remember that everyone who can read it can read what users asked.

What comes back from the store is checked before it is shown: only text and known shapes pass, and links are checked against `allowed_link_hosts=` again.

## With `keep_history=`

`keep_history=` shows the same conversation again after a reload of the same tab, from server memory. It works with or without `history=`. With both, the conversation goes on in the same file after a reload.
