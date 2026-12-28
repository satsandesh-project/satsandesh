# Print the week (`/digest`)
Pick a language and a week (this week to three weeks back) and press "Print this week".
The console asks `GET /admin/digest` and downloads the PDF; the admin opens it and prints it.
This week is left to the gateway, which uses the admin's own time zone. Earlier weeks are named
here by ISO week in India time. With `CONSOLE_SOURCE=fixture` it downloads a one-line sample.
The token must be an admin's. Nothing is sent to anyone from this page.
