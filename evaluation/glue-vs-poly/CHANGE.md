# Change request (same for both versions)

The expense tracker in this folder already meets SPEC.md. Keep everything in SPEC.md working and
add the following. Same rules as before: Python owns the data and the statistics, Node.js owns the
web server; standard libraries only.

1. **Notes.** `POST /api/expenses` accepts an optional `"note"` (text, at most 200 characters after
   trimming; longer or not text -> 400 with `{"error": text}`). Missing note = empty text.
2. **List.** `GET /api/expenses?month=YYYY-MM` -> 200 with a JSON array of that month's expenses,
   each `{"id": integer, "amount": number, "category": text, "date": "YYYY-MM-DD", "note": text}`,
   sorted by date, then id. Missing or malformed month -> 400 with `{"error": text}`.
3. **Delete.** `DELETE /api/expenses/<id>` -> 204 with no body when it existed; 404 with
   `{"error": text}` when there is no such expense (or the id is not a whole number).
   A deleted expense no longer appears in the list or in the summary.
4. **Category filter.** `GET /api/summary?month=YYYY-MM&category=NAME` -> the same summary shape,
   counting only that category (`by_category` then has at most that one key). Without
   `category`, the summary is unchanged.
5. **Page.** The page shows the month's list with notes, and a delete button per expense.

Test it yourself before finishing.
