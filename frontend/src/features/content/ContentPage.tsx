import { EmptyState } from "../../components/EmptyState";
import { Page } from "../../components/Page";

export function ContentPage() {
  return (
    <Page title="Content" description="Course content packages.">
      <EmptyState title="This screen is not built yet.">
        <p>It will list the content packages and where each one stands.</p>
      </EmptyState>
    </Page>
  );
}
