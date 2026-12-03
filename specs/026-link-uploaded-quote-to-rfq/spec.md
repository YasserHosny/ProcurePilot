# Feature Specification: Link an Uploaded Quotation to the RFQ It Answers

**Feature Branch**: `026-link-uploaded-quote-to-rfq`
**Created**: 2026-12-03
**Status**: Draft. Owner decisions 2026-12-03 (which RFQs can be linked, suppliers added on the spot,
changes allowed until authorize, a preselected suggestion) are recorded below.
**Tracking**: Jira PPS-246 (plan ID P-219), found in the round-1 open-findings review of 2026-12-03
**Input**: A buyer who receives a supplier's quote outside the RFQ's email thread (a WhatsApp photo, a PDF
forwarded from their own inbox) uploads it and says which RFQ it answers. From then on, the quote is one of
that RFQ's replies, exactly as if the supplier had answered the RFQ email.

## Why now

Many restaurant suppliers in Egypt and Saudi Arabia answer on WhatsApp, not by email. Today only an email
reply in the RFQ's own thread becomes one of the RFQ's replies. A quote the buyer uploads goes through
extraction, review and matching, but the RFQ never sees it:

- It isn't listed in RFQ Details › Responses, so the landed-cost comparison and the «Lowest landed cost»
  marks leave it out.
- It doesn't get RFQ-aware matching (spec 023), so the buyer matches by hand lines the RFQ already named.
- The guardrail (ADR-019) doesn't count it, and the RFQ split (spec 024) can't use it.
- The supplier still shows as "no reply", and a reminder can still be sent to a supplier who has answered.

The demo rounds never showed this gap: الذهبي's "WhatsApp photo" was emailed as a reply to the RFQ.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Link a quote to its RFQ when uploading it (Priority: P1)

The buyer receives الذهبي's quote as a WhatsApp photo. They upload it, choose الذهبي as the supplier, and
choose the RFQ it answers. Because الذهبي has exactly one open RFQ without a reply from them, that RFQ is
already selected; the buyer checks it and uploads. After extraction and review, the quote is one of the RFQ's
replies.

**Why this priority**: it closes the gap for the most common case: a supplier the RFQ was sent to answers on
another channel.

**Independent Test**: send an RFQ to two suppliers, upload a photo quote for one of them linked to the RFQ,
review and authorize it, and check RFQ Details › Responses, the matches and the reminder state.

**Acceptance Scenarios**:

1. **Given** an RFQ sent to الذهبي and الوفرة, **When** the buyer uploads a photo quote with supplier الذهبي and
   picks that RFQ, **Then** RFQ Details › Responses lists the quote under الذهبي, marked as uploaded (not
   emailed), with who uploaded it and when.
2. **Given** that linked quote, **When** the buyer authorizes it, **Then** its lines are matched against the
   RFQ's lines the same way an emailed reply's are (spec 023), with no manual matching for products the RFQ
   named.
3. **Given** that linked quote, **When** the buyer opens the RFQ's recipients, **Then** الذهبي shows as
   replied, and no reminder can be sent to them.
4. **Given** الذهبي has exactly one linkable RFQ that has no reply from them, **When** the buyer chooses
   الذهبي on the upload page, **Then** that RFQ is preselected, and nothing is linked until the buyer uploads.
5. **Given** الذهبي has two linkable RFQs without a reply from them, **When** the buyer chooses الذهبي,
   **Then** no RFQ is preselected and the picker lists both, each with enough detail to tell them apart.

---

### User Story 2 - Linked replies count everywhere an emailed reply counts (Priority: P1)

One supplier replies by email and the other on WhatsApp. Once both quotes are authorized and matched, the RFQ
behaves exactly as if both had replied by email.

**Why this priority**: a link that shows in the list but is left out of the guardrail or the split would
mislead the buyer about the cheapest option.

**Independent Test**: on an RFQ with one emailed reply and one linked upload, run the guardrail and the split
and compare the outcome with the same two quotes both received by email.

**Acceptance Scenarios**:

1. **Given** a workspace with an enabled guardrail and an RFQ whose two replies are one emailed and one
   linked upload, **When** both are authorized and matched, **Then** the guardrail evaluates both replies,
   and while the linked upload is still in review, it holds back as it does for an emailed reply in review.
2. **Given** the same RFQ without a guardrail, **When** the buyer chooses **Split between suppliers**,
   **Then** the split is priced from both replies, and preparing requests works for both suppliers.
3. **Given** a linked upload, **When** a request is prepared from it, **Then** the request names the RFQ and
   the quote as its source, exactly as for an emailed reply.

---

### User Story 3 - Link a quote from a supplier the RFQ wasn't sent to (Priority: P2)

The buyer also asked خضار القصيم on WhatsApp, although the RFQ wasn't emailed to them. When the buyer links
their quote to the RFQ, خضار القصيم is added to the RFQ as a recipient marked «Added manually».

**Why this priority**: buyers often ask an extra supplier by phone or message after sending the RFQ. Without
this, the cheaper option can't enter the comparison.

**Independent Test**: link an upload from a supplier who isn't a recipient, and check the recipients list,
Responses, and that no email or reminder goes to that supplier.

**Acceptance Scenarios**:

1. **Given** an RFQ not sent to خضار القصيم, **When** the buyer links خضار القصيم's quote to it, **Then** the
   picker says the supplier will be added to the RFQ, and after linking, خضار القصيم appears among the
   recipients marked «Added manually» with their reply.
2. **Given** a recipient added manually, **When** anyone looks at the RFQ's reminders, **Then** no reminder
   can be sent to that recipient, and no RFQ email is ever sent to them.

---

### User Story 4 - Fix the link while the quote is in review (Priority: P2)

The buyer linked a quote to the wrong RFQ, or forgot to link it. In quotation review, before **Confirm &
Authorize**, they set, change or remove the link.

**Why this priority**: mistakes at upload are likely when a supplier has several open RFQs; they must be
fixable before matching runs.

**Independent Test**: link a quote to RFQ A, change it to RFQ B in review, authorize, and check that only RFQ
B lists it and that matching used RFQ B's lines.

**Acceptance Scenarios**:

1. **Given** a quote in review linked to RFQ A, **When** the buyer changes the link to RFQ B, **Then** RFQ A
   no longer lists it and RFQ B does, and both changes are recorded in the audit trail.
2. **Given** a quote in review with no link, **When** the buyer links it, **Then** it behaves as if linked at
   upload.
3. **Given** an authorized quote, **When** the buyer opens it, **Then** the link is shown read-only, with no
   way to change it.
4. **Given** a quote linked by its email thread, **When** the buyer opens it in review, **Then** the link is
   shown read-only: only links made by a person can be changed.

---

### Edge Cases

- **RFQ not linkable**: a draft, converted or cancelled RFQ isn't offered in the picker, and a link attempt
  that reaches the server for one is refused with a message saying why. An RFQ past its needed-by date is
  still linkable, as a late emailed reply is accepted today.
- **The RFQ converts while the buyer is choosing**: another member prepares a request from the RFQ, or the
  guardrail fires, between opening the picker and linking. The link is refused, and the buyer is told the
  RFQ has already been converted.
- **Quote has no supplier yet**: the RFQ picker is available only once a supplier is chosen.
- **The supplier changes in review**: changing the quote's supplier removes its RFQ link; the buyer links
  again if needed.
- **Removing the last reply**: when a link is removed or changed and the RFQ has no replies left, it shows
  as sent again, not responded. A supplier added manually who has no reply left is removed from the
  recipients.
- **Same supplier replies twice**: a linked upload and an emailed reply from the same supplier to the same
  RFQ are both kept, as two emailed replies are today.
- **Quote refused**: a refused linked quote stays linked and counts as a settled, refused reply, as for
  email.
- **Another workspace's RFQ**: linking to an RFQ id from another workspace answers "not found".
- **Permissions**: only members who can see an RFQ and its replies can link a quote to it or see it in the
  picker. Viewers and approvers can't link.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The upload page MUST let the buyer choose the RFQ a quote answers, once a supplier is chosen.
  The choice is optional.
- **FR-002**: Quotation review MUST let the buyer set, change or remove the RFQ link until the quote is
  authorized. After authorize, the link MUST be read-only.
- **FR-003**: Only RFQs that are sent or responded MAY be linked, including after their needed-by date. Draft,
  converted and cancelled RFQs MUST be refused.
- **FR-004**: When the supplier has exactly one linkable RFQ with no reply from them, the picker MUST
  preselect it. Nothing MUST be linked without the buyer's explicit confirmation (uploading or saving).
- **FR-005**: The picker MUST show, for each RFQ, enough to tell RFQs apart: when it was sent, its
  needed-by date, its items, and whether the supplier was sent it.
- **FR-006**: Linking a quote whose supplier wasn't sent the RFQ MUST add that supplier as a recipient
  marked «Added manually». No RFQ email and no reminder MUST ever go to such a recipient.
- **FR-007**: A linked quote MUST be one of the RFQ's replies everywhere an emailed reply is: RFQ Details ›
  Responses and its landed-cost comparison, RFQ-aware matching, the guardrail's evaluation, the RFQ split
  and request preparation, the recipient's replied state, and reminder blocking.
- **FR-008**: Responses MUST show how each reply arrived: by email, or uploaded by a named member.
- **FR-009**: Links made from an email thread MUST stay read-only. Only links made by a person can be
  changed or removed.
- **FR-010**: Linking, changing and removing a link, and adding a recipient manually, MUST each write an
  audit event naming the member, the quote, the RFQ and the supplier.
- **FR-011**: Linking MUST be refused if the RFQ is converted or cancelled at the moment of linking, even if
  it was linkable when the picker opened.
- **FR-012**: When a link is removed or moved, the RFQ's state MUST stay consistent: an RFQ with no replies
  left shows as sent, and a manually added recipient with no reply left is removed.
- **FR-013**: Changing a quote's supplier in review MUST remove its RFQ link.
- **FR-014**: Linking MUST be possible only for members who can see the RFQ and its replies. A link attempt
  on an RFQ the member can't see, or from another workspace, MUST answer "not found".
- **FR-015**: Members MUST NOT gain any general ability to create, change or delete RFQ replies or
  recipients; the only new write path is linking as specified here, enforced by the database.
- **FR-016**: Every new label, hint and message MUST be available in English and Arabic and read correctly
  right to left.

### Key Entities

- **RFQ reply (response)**: one quote answering one RFQ from one recipient. Gains how it arrived (email
  thread or a member's link) and, for a link, who made it.
- **RFQ recipient**: a supplier on an RFQ. Gains «Added manually»: added by linking a quote, never emailed,
  never reminded.
- **Quotation**: unchanged, except that its RFQ link can be set while it is in review.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a live round on a demo workspace with one emailed reply and one uploaded photo quote, both
  appear in the RFQ's Responses, both are matched with no manual matching for products the RFQ named, and the
  split and the guardrail give the same result as when both arrive by email.
- **SC-002**: Linking a quote at upload, when the RFQ is preselected, adds no more than one action (checking
  the preselection) to the upload.
- **SC-003**: No reminder can be sent to a supplier whose reply was linked, or to a recipient added manually:
  zero in the live round.
- **SC-004**: The cross-tenant isolation suite shows zero links across workspaces, and members without access
  to an RFQ can't link to it or see it in the picker.
- **SC-005**: Every link change in the live round (link, move, remove, recipient added) appears in the audit
  trail with the member who made it.

## Assumptions

- Who may link follows who may already see and work with an RFQ and its replies today (the owner, and buyers
  for the RFQs they can see). No new role is introduced.
- A quote answers at most one RFQ.
- The landed-cost, VAT and pack rules for a linked reply are the same as for an emailed one (ADR-020,
  ADR-021); nothing about pricing changes.
- RFQ-aware matching already reads the RFQ when it prepares matches after authorize, so a link made before
  authorize needs no new matching trigger.

## Out of scope

- Delivery or opened status for RFQ emails (PPS-242).
- Changing a link after the quote is authorized, or re-running matching against another RFQ.
- Linking automatically without the buyer's confirmation.
- Receiving quotes from WhatsApp directly (a WhatsApp channel or integration); the buyer still uploads.
