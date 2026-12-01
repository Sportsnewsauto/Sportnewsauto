-- Let explicit thumbnail repair requests proceed when an older episode-generation
-- job is parked between attempts, while preserving one active job per workspace.
--
-- A generation job is considered parked only when generation_in_progress is
-- explicitly false and its lease heartbeat has been quiet for at least ten
-- minutes. A live generation job (true, missing, or recently updated) continues
-- to block other jobs for the same workspace.
--
-- Within one workspace, an explicit thumbnail repair is selected before
-- ordinary queued generation/publishing work.

create or replace function public.claim_next_publishing_job(p_worker_id text)
returns setof public.publishing_jobs
language plpgsql
security definer
set search_path to ''
as $function$
declare
  v_job public.publishing_jobs%rowtype;
  v_owner_id uuid;
begin
  if p_worker_id is null
     or pg_catalog.length(pg_catalog.btrim(p_worker_id)) = 0
     or pg_catalog.length(p_worker_id) > 200 then
    raise exception 'A valid worker ID is required to claim a publishing job.';
  end if;

  -- Repeated calls from the same worker resume its current claim.
  select j.*
    into v_job
    from public.publishing_jobs as j
    where j.status = 'processing'
      and j.worker_id = p_worker_id
    order by j.worker_claimed_at desc nulls last, j.created_at asc
    limit 1;

  if found then
    return next v_job;
    return;
  end if;

  -- A parked generation checkpoint is not an active worker. Do not let its
  -- orphaned processing status indefinitely block a requested thumbnail repair.
  for v_owner_id in
    select j.owner_id
      from public.publishing_jobs as j
      where j.status = 'queued'
        and not exists (
          select 1
            from public.publishing_jobs as active
            where active.owner_id = j.owner_id
              and active.status = 'processing'
              and not (
                active.job_type = 'generate_episode'
                and active.payload @> '{"generation_in_progress": false}'::jsonb
                and active.updated_at < pg_catalog.now() - interval '10 minutes'
              )
        )
      group by j.owner_id
      order by pg_catalog.min(j.created_at)
  loop
    if pg_catalog.pg_try_advisory_xact_lock(
      pg_catalog.hashtextextended(v_owner_id::text, 0)
    ) then
      select j.*
        into v_job
        from public.publishing_jobs as j
        where j.owner_id = v_owner_id
          and j.status = 'queued'
        order by
          case when j.job_type = 'repair_thumbnail' then 0 else 1 end,
          j.created_at asc,
          j.id asc
        for update skip locked
        limit 1;

      if found then
        update public.publishing_jobs as j
          set status = 'processing',
              worker_id = p_worker_id,
              worker_claimed_at = pg_catalog.now(),
              updated_at = pg_catalog.now()
          where j.id = v_job.id
          returning j.* into v_job;

        return next v_job;
        return;
      end if;
    end if;
  end loop;

  return;
end;
$function$;

comment on function public.claim_next_publishing_job(text) is
  'Atomically claims one job per workspace, prioritizes explicit thumbnail repairs, and allows repair to bypass only a stale parked generation checkpoint.';
