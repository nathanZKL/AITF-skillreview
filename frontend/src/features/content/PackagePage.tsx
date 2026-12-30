import { useParams } from "react-router-dom";
import { EmptyState } from "../../components/EmptyState";
import { Page } from "../../components/Page";

export function PackagePage() {
  const { id } = useParams();
  return (
    <Page title={`Content package ${id}`} description="One course content package.">
      <EmptyState title="This screen is not built yet.">
        <p>It will show the materials in this package and their review status.</p>
      </EmptyState>
    </Page>
  );
}
