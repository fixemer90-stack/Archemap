import { useState, useRef, useEffect } from "react";
import { Button } from "@/components/ui/button";
import { useAuthStore } from "@/stores/auth-store";
import {
  continueSelfReport,
  generateAstrotypeV2Report,
  fetchAstrotypeV2GenerationStatus,
  fetchAstrotypeV2Progress,
  fetchAstrotypeV2Report,
  type AstrotypeV2FullReportResponse as Detail,
} from "@/lib/api/astrotype-v2";

type Job = { generation_id?: string; report_id: string };
interface Props {
  profileId: string;
  data: Detail;
  onSelect: (detail: Detail) => void;
}

export function SelfEditions({ profileId, data, onSelect }: Props) {
  const owner = useAuthStore((state) => state.user?.id);
  const id = data.report.id;
  const slot = `self:upgrade:${owner}:${profileId}:${id}`;
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [job, setJob] = useState<Job | undefined>(() =>
    data.active_report_id === id &&
    data.candidate_report_id &&
    data.candidate_report_id !== id
      ? { report_id: data.candidate_report_id }
      : undefined,
  );
  const [refresh, setRefresh] = useState(0);
  const [progress, setProgress] = useState<{
    message: string;
    retry: boolean;
  }>();
  const operation = useRef<AbortController | null>(null);
  const active = id === data.active_report_id;
  const canUpgrade =
    active &&
    data.report.narrative_version !== "self_v3" &&
    data.can_upgrade &&
    ["ready", "complete"].includes(data.report.status);

  const canContinue = active && progress?.retry === true;

  useEffect(() => () => operation.current?.abort(), []);

  // Observe only the candidate's progress. Never substitute its draft for the publication.
  useEffect(() => {
    if (!job) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    let attempts = 0;
    async function poll(candidate: Job) {
      try {
        signal.throwIfAborted();
        const status = candidate.generation_id
          ? await fetchAstrotypeV2GenerationStatus(
              candidate.generation_id,
              signal,
            )
          : await fetchAstrotypeV2Progress(candidate.report_id, signal);
        signal.throwIfAborted();
        if (
          !status.generation_id ||
          (candidate.generation_id &&
            status.generation_id !== candidate.generation_id) ||
          status.report_id !== candidate.report_id ||
          status.narrative_version !== "self_v3"
        )
          throw new Error();
        if (!candidate.generation_id) {
          setJob({
            report_id: candidate.report_id,
            generation_id: status.generation_id,
          });
          return;
        }
        if (status.status === "complete") {
          const next = await fetchAstrotypeV2Report(
            candidate.report_id,
            signal,
          );
          signal.throwIfAborted();
          if (
            next.report.id !== candidate.report_id ||
            next.active_report_id !== candidate.report_id ||
            next.report.status !== "complete" ||
            next.report.narrative_version !== "self_v3" ||
            next.progress.generation_id !== candidate.generation_id
          )
            throw new Error();
          try {
            sessionStorage.removeItem(slot);
          } catch {
            /* A storage failure must not block publication. */
          }
          onSelect(next);
          return;
        }
        const stopped = ["partial", "narrative_failed", "failed"].includes(
          status.status,
        );
        const count = status.total_segments
          ? ` Готово ${status.ready_segments} из ${status.total_segments}.`
          : "";
        setProgress({
          message:
            (stopped
              ? "Новая редакция пока не готова."
              : "Готовим новую редакцию.") + count,
          retry: stopped && status.can_retry === true,
        });
        if (!stopped) {
          if (++attempts >= 120) throw new Error();
          timer = window.setTimeout(() => void poll(candidate), 5000);
        }
      } catch {
        if (!signal.aborted) setError(true);
      }
    }
    void Promise.resolve().then(() => poll(job));
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [job, refresh, slot, onSelect]);

  async function submit() {
    if (operation.current || !(job ? canContinue : canUpgrade)) return;
    const controller = new AbortController();
    operation.current = controller;
    const { signal } = controller;
    setBusy(true);
    setError(false);
    setConfirm(false);
    try {
      if (job) {
        if (!job.generation_id) return;
        await continueSelfReport(job.report_id, job.generation_id, signal);
        signal.throwIfAborted();
        setProgress(undefined);
        setRefresh((n) => n + 1);
      } else {
        const request = sessionStorage.getItem(slot) ?? crypto.randomUUID();
        sessionStorage.setItem(slot, request);
        const receipt = await generateAstrotypeV2Report(
          profileId,
          false,
          signal,
          request,
        );
        signal.throwIfAborted();
        const { generation_id, report_id } = receipt;
        if (
          !generation_id ||
          !report_id ||
          report_id === id ||
          receipt.profile_id !== profileId ||
          receipt.previous_report_id !== id ||
          receipt.narrative_version !== "self_v3"
        )
          throw new Error();
        const candidate = { generation_id, report_id };
        setJob(candidate);
      }
    } catch {
      if (!signal.aborted) setError(true);
    } finally {
      if (!signal.aborted) {
        operation.current = null;
        setBusy(false);
      }
    }
  }
  const history = data.history?.filter((item) => item.report_id !== id) ?? [];
  if (!canUpgrade && !job && !history.length && active) return null;
  return (
    <section
      aria-label="Редакции портрета"
      className="space-y-3 text-text-secondary"
    >
      <EditionHistory data={data} onSelect={onSelect} profileId={profileId} />
      {error && (
        <p role="alert">
          Не удалось подтвердить статус новой редакции. Ваш портрет по-прежнему
          доступен.
        </p>
      )}
      {busy || job ? (
        <div className="space-y-3">
          <p role="status">
            {busy || !progress
              ? "Проверяем статус новой редакции…"
              : progress.message}
          </p>
          {!busy && error && (
            <Button
              variant="outline"
              onClick={() => {
                setError(false);
                setRefresh((n) => n + 1);
              }}
            >
              Обновить статус
            </Button>
          )}
          {!busy && !error && canContinue && (
            <Button
              className="h-auto whitespace-normal"
              variant="outline"
              onClick={submit}
            >
              Продолжить подготовку редакции
            </Button>
          )}
        </div>
      ) : !canUpgrade ? null : confirm ? (
        <div className="space-y-3">
          <p>
            Создадим отдельную редакцию портрета по данным вашего профиля. Когда
            она будет готова, она станет основной. Этот текст и его PDF
            останутся в истории.
          </p>
          <div className="flex flex-wrap gap-3">
            <Button onClick={submit}>Создать новую редакцию</Button>
            <Button variant="outline" onClick={() => setConfirm(false)}>
              Отмена
            </Button>
          </div>
        </div>
      ) : (
        <Button variant="outline" onClick={() => setConfirm(true)}>
          Обновить портрет
        </Button>
      )}
    </section>
  );
}
function EditionHistory({ data, onSelect, profileId }: Props) {
  const active = data.active_report_id;
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  async function open(id: string) {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setFailed(false);
    try {
      const next = await fetchAstrotypeV2Report(id, controller.signal);
      controller.signal.throwIfAborted();
      if (
        next.report.id !== id ||
        (next.profile && next.profile.id !== profileId) ||
        !["ready", "complete"].includes(next.report.status) ||
        !next.history?.some((item) => item.report_id === id)
      )
        throw new Error();
      onSelect(next);
    } catch {
      if (!controller.signal.aborted) setFailed(true);
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  }
  const others =
    data.history?.filter((item) => item.report_id !== active) ?? [];
  if (!active) return null;
  return (
    <>
      {failed && (
        <p role="alert">Не удалось открыть редакцию. Попробуйте ещё раз.</p>
      )}
      {active !== data.report.id ? (
        <div className="flex flex-wrap items-center gap-3">
          <span>Вы читаете сохранённую редакцию.</span>
          <Button
            variant="outline"
            disabled={loading}
            onClick={() => open(active)}
          >
            К текущей редакции
          </Button>
        </div>
      ) : (
        others.length > 0 && (
          <details>
            <summary className="cursor-pointer py-3 font-medium text-text-primary">
              История редакций
            </summary>
            <ul>
              {others.map((item) => (
                <li key={item.report_id}>
                  <button
                    className="min-h-11 cursor-pointer py-2 text-left underline underline-offset-4"
                    disabled={loading}
                    onClick={() => open(item.report_id)}
                  >
                    {item.report_id === data.previous_report_id
                      ? "Предыдущая редакция"
                      : "Редакция"}{" "}
                    · {new Date(item.created_at).toLocaleString("ru-RU")}
                  </button>
                </li>
              ))}
            </ul>
          </details>
        )
      )}
    </>
  );
}
