import type { ReactNode } from "react";
import { Link, Navigate, Route, Routes } from "react-router-dom";
import { Page } from "../components/Page";
import { ContentPage } from "../features/content/ContentPage";
import { PackagePage } from "../features/content/PackagePage";
import { DeliveryPage } from "../features/delivery/DeliveryPage";
import { ExportsPage } from "../features/exports/ExportsPage";
import { HistoryPage } from "../features/history/HistoryPage";
import { HomePage } from "../features/home/HomePage";
import { SettingsPage } from "../features/settings/SettingsPage";
import { SignInPage } from "../features/sign-in/SignInPage";
import { SkillsPage } from "../features/skills/SkillsPage";
import { SpecializationPage } from "../features/specializations/SpecializationPage";
import { SpecializationsPage } from "../features/specializations/SpecializationsPage";
import { SyllabiPage } from "../features/syllabi/SyllabiPage";
import { AppShell } from "./AppShell";
import { useAuth } from "./auth";

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <p className="loading">Loading...</p>;
  return user ? children : <Navigate to="/sign-in" replace />;
}

function NotFoundPage() {
  return (
    <Page title="Page not found">
      <p>
        This address does not lead anywhere. <Link to="/">Go to the home page</Link>.
      </p>
    </Page>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/sign-in" element={<SignInPage />} />
      <Route element={<RequireAuth><AppShell /></RequireAuth>}>
        <Route path="/" element={<HomePage />} />
        <Route path="/skills" element={<SkillsPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/syllabi" element={<SyllabiPage />} />
        <Route path="/specializations" element={<SpecializationsPage />} />
        <Route path="/specializations/:id" element={<SpecializationPage />} />
        <Route path="/content" element={<ContentPage />} />
        <Route path="/content/:id" element={<PackagePage />} />
        <Route path="/delivery" element={<DeliveryPage />} />
        <Route path="/exports" element={<ExportsPage />} />
        <Route path="/history" element={<HistoryPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
