import { EmptyState } from "../../components/EmptyState";
import { Page } from "../../components/Page";

export function HistoryPage() {
  return (
    <Page title="History" description="A record of changes.">
      <EmptyState title="This screen is not built yet.">
        <p>It will show who changed what, and when.</p>
      </EmptyState>
    </Page>
  );
}
