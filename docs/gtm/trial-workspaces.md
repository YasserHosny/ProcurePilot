# Trial and extra demo workspaces on hosted

Recorded 2026-12-03 (PPS-261) from a read-only look at the hosted database. The session that created
the three trial workspaces ran on a machine that is now offline, and nothing in git recorded them. Any
onboarding note or credentials record it kept is on that machine.

Credentials are never kept here. The owner logins are plus-addresses on the Iron Systems contact
mailbox: only the tag is written below, the same way [`demo-tenant/README.md`](demo-tenant/README.md)
handles the owner's Gmail.

## Restaurant trials

Three Saudi restaurant trial workspaces, created on 2026-11-30 from platform invitations.

| Workspace | Slug | Language | Owner login tag | Last owner sign-in (UTC) |
|---|---|---|---|---|
| «مطبخ بيت الهيل» | `mtbkh-byt-alhyl` | English | `+pp-trial-hail` | 2026-12-01 13:47 |
| «مشويات ركن الجمر» | `mshwyat-rkn-aljmr` | English | `+pp-trial-jamr` | 2026-11-30 19:21 |
| «مطعم سدرة الشمال» | `mtam-sdra-alshmal` | Arabic | `+pp-trial-sidra` | 2026-12-01 19:27 |

What all three have in common (as of 2026-12-03):

- Region SA, currency SAR, not flagged `is_demo`. Each has one member, its owner, whose email is
  confirmed.
- **Empty**: no suppliers, products, quotations or invitations yet.
- **Email ingestion has never been set up.** The workspace has no inbound address until an owner
  saves Email Ingestion Settings, so an RFQ sent now goes out from `noreply@` and the send dialog
  warns that replies won't be captured (PPS-255).

## «مطاعم الواحة — ديمو»

A fourth Saudi workspace, created on 2026-12-01 and not listed with the demo tenants. Its slug is
`mtaam-alwaha-dymw` and its owner login tag is `+pp-sa-demo-owner`. It has two members, 3 suppliers,
20 products, 4 quotations and 6 invitations. Its language is Arabic and email ingestion is not set up.
It is not flagged `is_demo`. It may be the workspace the restaurant tutorial video (#621) was
recorded in; nothing in git says so.

## Open questions

1. **Language:** two trials default to English and one to Arabic, although all three have Arabic
   names. Is that per restaurant, or a slip?
2. **Hand-over:** did each restaurant receive its login? The owner logins sit on the Iron Systems
   mailbox, so the sign-ins above may be the setup session's, not the restaurants'.
3. **«مطاعم الواحة — ديمو»:** should it be flagged `is_demo` and listed in
   [`demo-tenant/README.md`](demo-tenant/README.md) next to «مطاعم سند» and «مطاعم رواق»?

To refresh this page, query hosted read-only: `tenant` rows by slug, the owner's `membership` and
`auth.users.last_sign_in_at`, and counts from `supplier`, `workspace_product`, `quotation`,
`member_invitation` and `tenant_email_config`.
