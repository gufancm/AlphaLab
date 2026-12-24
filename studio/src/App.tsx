import { PicksPage } from "./pages/PicksPage";
import { PilotPage } from "./pages/PilotPage";
import { LoopPage } from "./pages/LoopPage";
import { Navigate, Route, Routes } from "react-router-dom";
import { StudioShell, WORKSPACES } from "./components/StudioShell";
import { HorizonsPage } from "./pages/HorizonsPage";
import { TeamPage } from "./pages/TeamPage";
import { LabPage } from "./pages/LabPage";
import { ResearchPage } from "./pages/ResearchPage";
import { FactorsPage } from "./pages/FactorsPage";
import { BacktestPage } from "./pages/BacktestPage";
import { StrategiesPage } from "./pages/StrategiesPage";
import { RunsPage } from "./pages/RunsPage";

/** One route tree per market workspace: "/research" ... for A-shares, "/us/research" ... for US. */
export function App() {
  return (
    <Routes>
      {WORKSPACES.map((w) => (
        <Route key={w.region} path={w.base || "/"} element={<StudioShell key={w.region} region={w.region} />}>
          <Route index element={<Navigate to={w.region === "cn" ? "/picks" : `${w.base}/research`} replace />} />
          {w.region === "cn" && <Route path="picks" element={<PicksPage />} />}
          {w.region === "cn" && <Route path="pilot" element={<PilotPage />} />}
          {w.region === "cn" && <Route path="loop" element={<LoopPage />} />}
          {w.region === "cn" && <Route path="team" element={<TeamPage />} />}
          {w.region === "cn" && <Route path="lab" element={<LabPage />} />}
          <Route path="horizons" element={<HorizonsPage />} />
          <Route path="research" element={<ResearchPage />} />
          <Route path="factors" element={<FactorsPage />} />
          <Route path="backtest" element={<BacktestPage />} />
          <Route path="strategies" element={<StrategiesPage />} />
          <Route path="runs" element={<RunsPage />} />
          <Route path="*" element={<Navigate to={w.region === "cn" ? "/picks" : `${w.base}/research`} replace />} />
        </Route>
      ))}
    </Routes>
  );
}
