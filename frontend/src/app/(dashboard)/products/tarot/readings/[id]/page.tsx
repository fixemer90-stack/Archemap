import { TarotReadingView } from "@/components/tarot/reading";

export default async function TarotReadingPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <TarotReadingView id={id} />;
}
