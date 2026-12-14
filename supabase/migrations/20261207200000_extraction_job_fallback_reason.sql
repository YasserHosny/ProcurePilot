-- 20261207200000_extraction_job_fallback_reason.sql — an extraction job keeps why the configured
-- Bedrock provider was skipped for Azure DI (PPS-284).
--
-- From 2026-09-08 every extraction ran on Azure DI while the worker was set to `bedrock`: its AWS
-- key was dead, the worker fell back on any exception, and the only trace was a warning in logs
-- bunny keeps for days. The worker now stores a fixed reason code with the job: the AWS error code
-- (e.g. UnrecognizedClientException) or the exception's class. The check keeps it an identifier, so
-- no document text (a parse error can quote the model's output) can be written here.
--
-- Find fallbacks with:
--   select fallback_reason, count(*) from extraction_job
--   where fallback_reason is not null group by 1;

alter table extraction_job
  add column fallback_reason text
    constraint extraction_job_fallback_reason_code
      check (fallback_reason ~ '^[A-Za-z_][A-Za-z0-9_]{0,99}$');
