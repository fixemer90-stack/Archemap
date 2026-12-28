"use client";

import Link from "next/link";
import { useCallback, useState } from "react";
import { useAuthStore } from "@/stores/auth-store";
import { useParams } from "next/navigation";

import { SelfEditions } from "@/components/astrotype-v2/report/SelfEditions";
import { V2ReportReader } from "@/components/astrotype-v2/report/V2ReportReader";
import styles from "@/components/report/reader-layout.module.css";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  downloadAstrotypeV2ReportPdf,
  type AstrotypeV2FullReportResponse,
} from "@/lib/api/astrotype-v2";
import { buildV2ReportReaderViewModel } from "@/lib/astrotype-v2/report-view-model";
import { useV2ReportGeneration } from "@/lib/astrotype-v2/use-v2-report-generation";

function ReportReturnAction() {
  return (
    <div className={`${styles.actions} flex justify-start`}>
      <Button variant="outline" asChild>
        <Link href="/dashboard">В кабинет</Link>
      </Button>
    </div>
  );
}

function ReportReady({
  profileId,
  report: source,
  isFollowingGeneration,
  refreshFailed,
  onRefresh,
  onRetry,
}: {
  profileId: string;
  onRefresh?: () => void;
  onRetry?: () => void;
  report: AstrotypeV2FullReportResponse;
  isFollowingGeneration: boolean;
  refreshFailed: boolean;
}) {
  const [selection, select] = useState<AstrotypeV2FullReportResponse>();
  const report = selection ?? source;
  const [isDownloadingPdf, setIsDownloadingPdf] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);

  const changeEdition = useCallback((next: AstrotypeV2FullReportResponse) => {
    setPdfError(null);
    select(next);
  }, []);
  async function handleDownloadPdf() {
    setIsDownloadingPdf(true);
    setPdfError(null);
    try {
      await downloadAstrotypeV2ReportPdf(report.report.id);
    } catch (error) {
      setPdfError(
        error instanceof Error ? error.message : "Не удалось скачать PDF.",
      );
    } finally {
      setIsDownloadingPdf(false);
    }
  }
  const viewModel = buildV2ReportReaderViewModel(report);
  return (
    <V2ReportReader
      key={report.report.id}
      editions={
        report.active_report_id && (
          <SelfEditions
            profileId={profileId}
            data={report}
            onSelect={changeEdition}
          />
        )
      }
      viewModel={viewModel}
      reportStatus={report.report.status}
      reportId={report.report.id}
      isFollowingGeneration={isFollowingGeneration}
      refreshFailed={refreshFailed}
      onRefresh={onRefresh}
      onRetry={onRetry}
      isDownloadingPdf={isDownloadingPdf}
      onDownloadPdf={handleDownloadPdf}
      pdfError={pdfError}
    />
  );
}

export default function AstrotypeV2ReportPage() {
  const params = useParams();
  const profileId = params.profileId as string;
  const owner = useAuthStore((state) => state.user?.id);
  if (!owner) return null;
  return <ProfileReport key={`${owner}:${profileId}`} profileId={profileId} />;
}

function ProfileReport({ profileId }: { profileId: string }) {
  const generation = useV2ReportGeneration(profileId);

  if (generation.report) {
    return (
      <ReportReady
        profileId={profileId}
        report={generation.report}
        onRefresh={generation.canRefresh ? generation.refreshStatus : undefined}
        onRetry={generation.canRetry ? generation.retry : undefined}
        isFollowingGeneration={
          generation.state === "polling" && Boolean(generation.generationId)
        }
        refreshFailed={generation.state === "failed"}
      />
    );
  }

  return (
    <main className={`${styles.frame} ${styles.stack} mx-auto max-w-3xl py-6`}>
      <ReportReturnAction />
      <Card>
        <CardHeader>
          <CardDescription>Натальный портрет</CardDescription>
          <CardTitle>
            {generation.state === "failed"
              ? "Не удалось подготовить отчёт"
              : "Готовим ваш отчёт"}
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4 text-sm leading-6 text-text-secondary">
          <p>
            {generation.canRefresh
              ? "Не удалось проверить готовность отчёта."
              : generation.error || generation.message}
          </p>
          {generation.canRefresh && (
            <Button variant="outline" onClick={generation.refreshStatus}>
              Обновить статус
            </Button>
          )}
          {generation.progress ? (
            <p className="text-xs text-muted-foreground">
              Готово разделов: {generation.progress.ready_segments}/
              {generation.progress.total_segments}
            </p>
          ) : null}
        </CardContent>
      </Card>
    </main>
  );
}
