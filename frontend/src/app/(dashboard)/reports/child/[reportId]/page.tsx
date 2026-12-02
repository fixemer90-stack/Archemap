import styles from "@/components/report/reader-layout.module.css";
import { ChildReportReader } from "@/components/child-report/child-report-reader";

export default async function ChildReportPage({
  params,
}: {
  params: Promise<{ reportId: string }>;
}) {
  const { reportId } = await params;
  return (
    <main className={styles.frame}>
      <ChildReportReader key={reportId} reportId={reportId} />
    </main>
  );
}
