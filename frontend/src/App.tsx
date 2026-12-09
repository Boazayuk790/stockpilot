import { useAuth } from "./auth-context";
import Dashboard from "./Dashboard";
import LoginPage from "./LoginPage";

export default function App() {
  const { me } = useAuth();
  return me ? <Dashboard me={me} /> : <LoginPage />;
}