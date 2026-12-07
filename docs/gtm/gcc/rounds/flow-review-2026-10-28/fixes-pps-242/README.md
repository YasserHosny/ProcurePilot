# Flow review 2026-10-28: RFQ recipients show Delivered or Bounced, checked live (PPS-242)

The owner's annotated RFQ History (O3) asked whether each supplier actually got the RFQ email. The recipients list
showed only «Sent», «Failed» or «Not sent». [#711](https://github.com/YasserHosny/ProcurePilot/pull/711) records
Mailgun's delivery events: «Delivered», and «Bounced» for a permanent failure. Opens are not tracked (owner decision
2026-12-07). Migration `20261207100000` was applied to hosted before merge.

Checked on hosted on 2026-12-07, after the deploy of 858ba79f, on «مطاعم رواق» as the owner, through Claude in Chrome.
Two test suppliers were added: «PPS-242 live check — delivers», with an address that accepts mail, and «PPS-242 live
check — bounces», with a mailbox that doesn't exist. The screenshots show supplier names only, no email addresses.

## Setup

The webhook was registered in the Mailgun dashboard as a **domain-level** webhook on `mail.procurepilot.iron-sys.com`,
for **Delivered** and **Permanent fail** only. Mailgun's «Test» got `200 {"status":"ignored"}` for both samples: the
signature verified, and the samples name no RFQ recipient.

## The run

1. **RFQ-000029**, sent about a minute after the webhook was created: Mailgun's log showed «Delivered» and «Failed
   (5.1.1 User does not exist)», but the API's log had no webhook request. Mailgun had not started posting to the new
   webhook yet, and it never retries a delivery notification, so these two outcomes were lost. Nothing in the app was
   wrong.
2. **RFQ-000030**, sent about 18 minutes after the webhook was created: both events were recorded within a second.
   «delivers» is `delivered`; «bounces» is `bounced`, with the reason «Not delivering to previously bounced address»
   (Mailgun suppressed the address after the first bounce). The bounce was recorded about 0.1 s before the send request
   returned, so the event that arrives early counts too, as designed.
3. **Arabic, RFQ History:** the recipients list reads «PPS-242 live check — delivers · مُسلَّم», with a green dot, and
   «… bounces · مرتد», with a red dot. The Recipients tab on RFQ Details shows the same.

   ![RFQ History recipients list in Arabic: مُسلَّم and مرتد](01-recipients-delivered-bounced-ar.jpg)

4. **English:** «Sent to 2 suppliers»: «Delivered 6:50 AM» and «Bounced 6:50 AM». The account was switched back to
   Arabic and to the workspace it started in afterwards.

   ![RFQ History recipients list in English: Delivered and Bounced](02-recipients-delivered-bounced-en.jpg)

## Found

- Mail sent in the first minute or so after a webhook is created can lose its events. The runbook says to wait before
  checking a new webhook.
- A bounced recipient is still offered a reminder, which Mailgun would refuse to deliver: P-258 (PPS-285), fixed in
  [#716](https://github.com/YasserHosny/ProcurePilot/pull/716) (below).

## No reminder after a bounce (PPS-285)

Checked on hosted later on 2026-12-07, after the deploy of 778d2c6c, on RFQ-000030's Recipients tab. Read-only. The
crops show the status and reminder columns only.

- **English:** «Bounced» has no reminder button and says «The RFQ email to this supplier bounced, so a reminder would
  not arrive. Check the address and send a new RFQ.» «Delivered» keeps the usual 24-hour rule.

  ![Recipients in English: Bounced, with the reason and no reminder](03-bounced-no-reminder-en.png)

- **Arabic:** «مرتد» says «ارتدّ بريد طلب عرض الأسعار إلى هذا المورد، لذا لن يصل التذكير…», and «مُسلَّم» keeps the
  24-hour rule.

  ![Recipients in Arabic: مرتد, with the reason and no reminder](04-bounced-no-reminder-ar.png)

## Result

Passed. A delivered RFQ email shows «Delivered», and one that bounced shows «Bounced», in English and Arabic, and a
bounced supplier is offered no reminder. PPS-242 and PPS-285 Done.

Test data left on hosted in «مطاعم رواق»: the two «PPS-242 live check» suppliers, and RFQ-000029 and RFQ-000030
(sent, needed by 14 December 2026).
