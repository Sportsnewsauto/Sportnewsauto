-- Parallel worker claiming for the shared Podcasti publishing queue.
-- Each runner owns at most one job at a time. PostgreSQL serializes claims
-- per workspace and uses SKIP LOCKED so independent workspaces run concurrently.

alter table public.publishing_jobs
  add column if not exists worker_id text,
  add column if not exists worker_claimed_at timestamptz;

create index if not exists publishing_jobs_queued_claim_order_idx
  on public.publishing_jobs (created_at, id)
  where status = 'queued';

create index if not exists publishing_jobs_processing_owner_idx
  on public.publishing_jobs (owner_id, updated_at)
  where status = 'processing';

create unique index if not exists publishing_jobs_one_active_job_per_worker_idx
  on public.publishing_jobs (worker_id)
  where status = 'processing' and worker_id is not null;

create or replace function public.claim_next_publishing_job(p_worker_id text)
returns setof public.publishing_jobs
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_job public.publishing_jobs%rowtype;
  v_owner_id uuid;
begin
  if p_worker_id is null or pg_catalog.length(pg_catalog.btrim(p_worker_id)) = 0
     or pg_catalog.length(p_worker_id) > 200 then
    raise exception 'A valid worker ID is required to claim a publishing job.';
  end if;

  -- A retry after an uncertain HTTP response returns this worker's existing
  -- claim instead of claiming a second job.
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

  -- Advisory transaction locks serialize claims by workspace, including the
  -- brief interval before a competing worker can see another worker's commit.
  -- This prevents two slots from generating jobs for the same account at once.
  for v_owner_id in
    select j.owner_id
      from public.publishing_jobs as j
      where j.status = 'queued'
        and not exists (
          select 1
            from public.publishing_jobs as active
            where active.owner_id = j.owner_id
              and active.status = 'processing'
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
        order by j.created_at asc, j.id asc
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
$$;

revoke all on function public.claim_next_publishing_job(text)
  from public, anon, authenticated, service_role;
grant execute on function public.claim_next_publishing_job(text)
  to service_role;

comment on function public.claim_next_publishing_job(text) is
  'Atomically claims one queued job for a worker, serializes claims per workspace, and supports safe retries using a stable worker ID.';
