"use client";

import {
  AlertCircle,
  Check,
  ExternalLink,
  Link2,
  Loader2,
  Mail,
  Plus,
  RefreshCw,
  Search,
  Send,
  Sparkles,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";

type ProspectStatus = "approved" | "pending" | "rejected" | "sent" | "failed" | "skipped";
type SessionStatus = "not_connected" | "connected" | "expired";
type RunState = "idle" | "discovering" | "sending" | "paused";
type SendChannel = "invite" | "inmail";

type Prospect = {
  id: number;
  name: string;
  company: string;
  title: string;
  location: string;
  profileUrl: string;
  matchReason: string;
  status: ProspectStatus;
};

const roleFilters = ["Manager", "Senior Manager", "Director", "VP"];
const areaFilters = [
  "Marketing",
  "PR",
  "Communications",
  "HR",
  "Business Tech",
  "GTM / Go-to-Market",
  "Growth",
  "Revenue",
  "Partnerships",
  "Universities",
];
const locationFilters = ["San Francisco", "San Jose", "Palo Alto", "Bay Area"];

const defaultTemplate =
  "Hey, I'm Saksham from SJSU! We're continuing our consulting program this Spring through the Marketing Association and would love to see if {{company}} is open to being a client. We've worked with Tesla, LinkedIn, Adobe & more. Happy to share details!";
const defaultInmailSubject = "Quick question for {{company}}";

const storageKey = "outreach-console-state-v3";

const statusLabels: Record<ProspectStatus, string> = {
  approved: "Approved",
  pending: "New",
  rejected: "Skipped",
  sent: "Invite sent",
  failed: "Failed",
  skipped: "Not available",
};

type OutreachTargetRow = {
  id: number;
  company: string | null;
  profile_url: string | null;
  name: string | null;
  headline: string | null;
  location: string | null;
  search_query: string | null;
  status: string | null;
};

const KNOWN_STATUSES: ProspectStatus[] = [
  "approved",
  "pending",
  "rejected",
  "sent",
  "failed",
  "skipped",
];

function mapRowToProspect(row: OutreachTargetRow): Prospect {
  const status = (KNOWN_STATUSES as string[]).includes(row.status || "")
    ? (row.status as ProspectStatus)
    : "pending";
  return {
    id: row.id,
    name: row.name || "LinkedIn member",
    company: row.company || "—",
    title: row.headline || "",
    location: row.location || "",
    profileUrl: row.profile_url || "#",
    matchReason: row.search_query || "Matched Bay Area leadership search",
    status,
  };
}

export default function OutreachConsole() {
  const [sessionStatus, setSessionStatus] = useState<SessionStatus>("not_connected");
  const [runState, setRunState] = useState<RunState>("idle");
  const [selectedCompanies, setSelectedCompanies] = useState<string[]>([]);
  const [companyDraft, setCompanyDraft] = useState("");
  const [selectedRoles, setSelectedRoles] = useState<string[]>(roleFilters);
  const [selectedAreas, setSelectedAreas] = useState<string[]>(areaFilters);
  const [selectedLocations, setSelectedLocations] = useState<string[]>(locationFilters);
  const [dailyCap, setDailyCap] = useState(5);
  const [sendChannel, setSendChannel] = useState<SendChannel>("invite");
  const [inmailSubject, setInmailSubject] = useState(defaultInmailSubject);
  const [template, setTemplate] = useState(defaultTemplate);
  const [prospects, setProspects] = useState<Prospect[]>([]);
  const [activity, setActivity] = useState<string[]>([
    "Welcome! Connect LinkedIn, add a few companies, then find people to invite.",
  ]);
  const [hydrated, setHydrated] = useState(false);
  const [busyAction, setBusyAction] = useState<"connect" | "discover" | "send" | null>(null);

  useEffect(() => {
    const stored = window.localStorage.getItem(storageKey);
    if (!stored) {
      setHydrated(true);
      return;
    }
    try {
      const parsed = JSON.parse(stored) as {
        sessionStatus?: SessionStatus;
        selectedCompanies?: string[];
        selectedRoles?: string[];
        selectedAreas?: string[];
        selectedLocations?: string[];
        dailyCap?: number;
        sendChannel?: SendChannel;
        inmailSubject?: string;
        template?: string;
        prospects?: Prospect[];
        activity?: string[];
      };
      // Validate every field before applying it. Malformed state (e.g. an
      // array field stored as a string by an older build) must never reach the
      // render or it crashes the whole page and leaves the buttons dead.
      const stringArray = (value: unknown): string[] | null =>
        Array.isArray(value) && value.every((item) => typeof item === "string")
          ? (value as string[])
          : null;

      if (parsed.sessionStatus) setSessionStatus(parsed.sessionStatus);
      const companies = stringArray(parsed.selectedCompanies);
      if (companies) setSelectedCompanies(companies);
      const roles = stringArray(parsed.selectedRoles);
      if (roles) setSelectedRoles(roles);
      const areas = stringArray(parsed.selectedAreas);
      if (areas) setSelectedAreas(areas);
      const locations = stringArray(parsed.selectedLocations);
      if (locations) setSelectedLocations(locations);
      if (typeof parsed.dailyCap === "number" && Number.isFinite(parsed.dailyCap)) {
        setDailyCap(parsed.dailyCap);
      }
      if (parsed.sendChannel === "invite" || parsed.sendChannel === "inmail") {
        setSendChannel(parsed.sendChannel);
      }
      if (typeof parsed.inmailSubject === "string") setInmailSubject(parsed.inmailSubject);
      if (typeof parsed.template === "string") setTemplate(parsed.template);
      const savedActivity = stringArray(parsed.activity);
      if (savedActivity) setActivity(savedActivity);
    } catch {
      window.localStorage.removeItem(storageKey);
    } finally {
      setHydrated(true);
    }
  }, []);

  useEffect(() => {
    if (!hydrated) return;
    window.localStorage.setItem(
      storageKey,
      JSON.stringify({
        sessionStatus,
        selectedCompanies,
        selectedRoles,
        selectedAreas,
        selectedLocations,
        dailyCap,
        sendChannel,
        inmailSubject,
        template,
        activity,
      }),
    );
  }, [
    sessionStatus,
    selectedCompanies,
    selectedRoles,
    selectedAreas,
    selectedLocations,
    dailyCap,
    sendChannel,
    inmailSubject,
    template,
    activity,
    hydrated,
  ]);

  async function loadProspects() {
    try {
      const response = await fetch("/api/prospects", { cache: "no-store" });
      const payload = (await response.json()) as {
        ok?: boolean;
        prospects?: OutreachTargetRow[];
        message?: string;
      };
      if (!response.ok || !payload.ok || !payload.prospects) {
        throw new Error(payload.message || "Could not load people.");
      }
      setProspects(payload.prospects.map(mapRowToProspect));
    } catch (error) {
      logActivity(error instanceof Error ? error.message : "Could not load people.");
    }
  }

  async function refreshSession() {
    try {
      const response = await fetch("/api/session-status", { cache: "no-store" });
      const payload = (await response.json()) as { ok?: boolean; connected?: boolean };
      if (payload.ok) {
        setSessionStatus(payload.connected ? "connected" : "not_connected");
      }
    } catch {
      // Leave the current status untouched if the check fails.
    }
  }

  useEffect(() => {
    void refreshSession();
    void loadProspects();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const counts = useMemo(() => {
    return prospects.reduce(
      (acc, prospect) => {
        acc[prospect.status] += 1;
        return acc;
      },
      {
        approved: 0,
        pending: 0,
        rejected: 0,
        sent: 0,
        failed: 0,
        skipped: 0,
      } satisfies Record<ProspectStatus, number>,
    );
  }, [prospects]);

  const approvedReady = prospects.filter((prospect) => prospect.status === "approved").length;
  const connected = sessionStatus === "connected";
  const hasCompanies = selectedCompanies.length > 0;
  const busy = busyAction !== null;

  function logActivity(message: string) {
    setActivity((items) => [message, ...items].slice(0, 40));
  }

  function toggleValue(value: string, values: string[], setter: (next: string[]) => void) {
    setter(values.includes(value) ? values.filter((item) => item !== value) : [...values, value]);
  }

  async function persistStatus(id: number, status: ProspectStatus) {
    const response = await fetch("/api/prospects", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, status }),
    });
    const payload = (await response.json().catch(() => ({}))) as { ok?: boolean; message?: string };
    if (!response.ok || !payload.ok) {
      throw new Error(payload.message || "Could not update this person.");
    }
  }

  async function setProspectStatus(id: number, status: ProspectStatus) {
    const previous = prospects;
    setProspects((current) =>
      current.map((prospect) => (prospect.id === id ? { ...prospect, status } : prospect)),
    );
    try {
      await persistStatus(id, status);
    } catch (error) {
      setProspects(previous);
      logActivity(error instanceof Error ? error.message : "Could not update this person.");
    }
  }

  async function approveAllPending() {
    const pending = prospects.filter((prospect) => prospect.status === "pending");
    if (!pending.length) return;
    setProspects((current) =>
      current.map((prospect) =>
        prospect.status === "pending" ? { ...prospect, status: "approved" } : prospect,
      ),
    );
    try {
      await Promise.all(pending.map((prospect) => persistStatus(prospect.id, "approved")));
      logActivity(`Approved ${pending.length} ${pending.length === 1 ? "person" : "people"}.`);
    } catch (error) {
      logActivity(error instanceof Error ? error.message : "Could not approve everyone.");
      await loadProspects();
    }
  }

  function addCompaniesFromDraft() {
    const parsed = companyDraft
      .split(/[\n,]/)
      .map((company) => company.trim())
      .filter(Boolean);
    if (!parsed.length) return;

    setSelectedCompanies((current) => {
      const seen = new Set(current.map((company) => company.toLowerCase()));
      const next = [...current];
      for (const company of parsed) {
        if (seen.has(company.toLowerCase())) continue;
        seen.add(company.toLowerCase());
        next.push(company);
      }
      return next;
    });
    setCompanyDraft("");
    logActivity(`Added ${parsed.length} ${parsed.length === 1 ? "company" : "companies"}.`);
  }

  function removeCompany(company: string) {
    setSelectedCompanies((current) => current.filter((item) => item !== company));
  }

  async function connectLinkedIn() {
    setBusyAction("connect");
    logActivity("Opening LinkedIn… finish signing in on the window that appears.");
    try {
      const response = await fetch("/api/connect-linkedin", { method: "POST" });
      const payload = (await response.json()) as { ok?: boolean; message?: string };
      if (!response.ok || !payload.ok) {
        throw new Error(payload.message || "Could not connect LinkedIn.");
      }
      await refreshSession();
      logActivity("LinkedIn connected. You're ready to find people.");
    } catch (error) {
      setSessionStatus("not_connected");
      logActivity(error instanceof Error ? error.message : "Could not connect LinkedIn.");
    } finally {
      setBusyAction(null);
    }
  }

  async function discoverProspects() {
    if (!selectedCompanies.length) {
      logActivity("Add at least one company first.");
      return;
    }
    setRunState("discovering");
    setBusyAction("discover");
    logActivity("Searching LinkedIn for people at your companies…");
    try {
      const response = await fetch("/api/discover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          companies: selectedCompanies,
          maxPages: 1,
          messageTemplate: template,
        }),
      });
      const payload = (await response.json()) as { ok?: boolean; message?: string };
      if (!response.ok || !payload.ok) {
        throw new Error(payload.message || "The search didn't finish.");
      }
      await loadProspects();
      logActivity("Search finished — review the people below.");
    } catch (error) {
      logActivity(error instanceof Error ? error.message : "The search couldn't start.");
    } finally {
      setBusyAction(null);
      setRunState("idle");
    }
  }

  async function sendInvites() {
    if (!approvedReady || busyAction !== null) return;
    const sendCount = Math.min(approvedReady, dailyCap);
    const label = sendChannel === "inmail" ? "Premium message" : "invite";
    const pluralLabel = sendChannel === "inmail" ? "Premium messages" : "invites";
    setRunState("sending");
    setBusyAction("send");
    logActivity(`Sending ${sendCount} ${sendCount === 1 ? label : pluralLabel}…`);
    try {
      const response = await fetch("/api/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          limit: sendCount,
          channel: sendChannel,
          subjectTemplate: inmailSubject,
        }),
      });
      const payload = (await response.json()) as { ok?: boolean; message?: string };
      if (!response.ok || !payload.ok) {
        throw new Error(payload.message || "Sending didn't finish.");
      }
      await loadProspects();
      logActivity(`Done sending ${pluralLabel}.`);
    } catch (error) {
      logActivity(error instanceof Error ? error.message : "Sending couldn't start.");
    } finally {
      setBusyAction(null);
      setRunState("idle");
    }
  }

  const previewCompany = selectedCompanies[0] || "the company";
  const renderedMessage = template.replace("{{company}}", previewCompany);
  const renderedSubject = inmailSubject.replace("{{company}}", previewCompany);
  const messageLimit = sendChannel === "inmail" ? 1900 : 300;
  const messageLength = renderedMessage.length;
  const subjectLength = renderedSubject.length;
  const messageOverLimit = messageLength > messageLimit;
  const subjectOverLimit = sendChannel === "inmail" && subjectLength > 200;
  const messageInvalid = !renderedMessage.trim() || messageOverLimit;
  const subjectInvalid = sendChannel === "inmail" && (!renderedSubject.trim() || subjectOverLimit);
  const reviewable = prospects.length > 0;

  return (
    <main className="page">
      <header className="topbar">
        <div className="brand">
          <span className="brandIcon">
            <Sparkles size={18} />
          </span>
          <span className="brandName">Outreach</span>
        </div>
        <span className={`conn ${connected ? "on" : "off"}`}>
          <span className="dot" />
          {connected ? "LinkedIn connected" : "Not connected"}
        </span>
      </header>

      <div className="wrap">
        <section className="hero">
          <h1>Send friendly LinkedIn invites to the right people</h1>
          <p>
            Connect your LinkedIn, add the companies you want to reach, and we&apos;ll find the right
            people for you to review and invite.
          </p>
          <ol className="steps">
            <StepChip n={1} label="Connect" done={connected} active={!connected} />
            <StepChip n={2} label="Add companies" done={hasCompanies} active={connected && !hasCompanies} />
            <StepChip n={3} label="Find &amp; send" done={counts.sent > 0} active={connected && hasCompanies} />
          </ol>
        </section>

        {/* Step 1 — Connect */}
        <section className="card">
          <div className="cardHead">
            <span className="stepNum">1</span>
            <div>
              <h2>Connect your LinkedIn</h2>
              <p>We open LinkedIn so you can sign in once. Nothing is sent without you.</p>
            </div>
          </div>
          <div className="cardBody">
            {connected ? (
              <div className="okRow">
                <span className="okBadge">
                  <Check size={16} /> Connected
                </span>
                <span className="okText">You&apos;re signed in and ready to go.</span>
                <button className="btn ghost" onClick={connectLinkedIn} disabled={busy}>
                  {busyAction === "connect" ? <Loader2 className="spin" size={16} /> : <RefreshCw size={16} />}
                  Reconnect
                </button>
              </div>
            ) : (
              <button className="btn primary big" onClick={connectLinkedIn} disabled={busy}>
                {busyAction === "connect" ? <Loader2 className="spin" size={18} /> : <Link2 size={18} />}
                {busyAction === "connect" ? "Opening LinkedIn…" : "Connect LinkedIn"}
              </button>
            )}
          </div>
        </section>

        {/* Step 2 — Companies + message */}
        <section className="card">
          <div className="cardHead">
            <span className="stepNum">2</span>
            <div>
              <h2>Who do you want to reach?</h2>
              <p>Add your target companies and set the note people will receive.</p>
            </div>
          </div>
          <div className="cardBody stack">
            <div className="field">
              <label htmlFor="companyDraft">Companies</label>
              <textarea
                id="companyDraft"
                className="textareaEl"
                rows={3}
                value={companyDraft}
                onChange={(event) => setCompanyDraft(event.target.value)}
                placeholder={"Type company names, one per line\nExample: Adobe\nExample: Salesforce"}
              />
              <button className="btn primary" onClick={addCompaniesFromDraft} disabled={!companyDraft.trim()}>
                <Plus size={16} /> Add companies
              </button>
            </div>

            {selectedCompanies.length > 0 ? (
              <div className="chips">
                {selectedCompanies.map((company) => (
                  <button key={company} className="chip removable" onClick={() => removeCompany(company)}>
                    {company}
                    <X size={13} />
                  </button>
                ))}
              </div>
            ) : (
              <p className="muted">No companies yet — add a few above to get started.</p>
            )}

            <p className="targetNote">
              We look for{" "}
              <strong>marketing, GTM, growth, revenue, communications, HR and partnerships leaders</strong> in the{" "}
              <strong>San Francisco Bay Area</strong>.
            </p>

            <details className="advanced">
              <summary>Fine-tune what we look for (optional)</summary>
              <div className="advancedBody">
                <FilterRow
                  title="Seniority"
                  values={roleFilters}
                  selected={selectedRoles}
                  onToggle={(value) => toggleValue(value, selectedRoles, setSelectedRoles)}
                />
                <FilterRow
                  title="Function"
                  values={areaFilters}
                  selected={selectedAreas}
                  onToggle={(value) => toggleValue(value, selectedAreas, setSelectedAreas)}
                />
                <FilterRow
                  title="Location"
                  values={locationFilters}
                  selected={selectedLocations}
                  onToggle={(value) => toggleValue(value, selectedLocations, setSelectedLocations)}
                />
              </div>
            </details>

            <div className="divider" />

            <div className="field">
              <label>Send as</label>
              <div className="segmented" role="group" aria-label="Send channel">
                <button
                  className={sendChannel === "invite" ? "active" : ""}
                  onClick={() => setSendChannel("invite")}
                  type="button"
                >
                  <Link2 size={15} /> Connection invite
                </button>
                <button
                  className={sendChannel === "inmail" ? "active" : ""}
                  onClick={() => setSendChannel("inmail")}
                  type="button"
                >
                  <Mail size={15} /> Premium message
                </button>
              </div>
            </div>

            {sendChannel === "inmail" && (
              <div className="field">
                <label htmlFor="inmailSubject">Premium message subject</label>
                <input
                  id="inmailSubject"
                  className="inputEl"
                  value={inmailSubject}
                  onChange={(event) => setInmailSubject(event.target.value)}
                />
                <div className="msgTools">
                  <span className={subjectOverLimit ? "count over" : "count"}>{subjectLength}/200</span>
                  <span className="muted small">
                    Use <code>{"{{company}}"}</code> for company-specific subjects.
                  </span>
                </div>
              </div>
            )}

            <div className="field">
              <label htmlFor="template">
                {sendChannel === "inmail" ? "Premium message body" : "Your invite note"}
              </label>
              <textarea
                id="template"
                className="textareaEl"
                rows={4}
                value={template}
                onChange={(event) => setTemplate(event.target.value)}
              />
              <div className="msgTools">
                <span className={messageOverLimit ? "count over" : "count"}>
                  {messageLength}/{messageLimit}
                </span>
                <span className="muted small">
                  Type <code>{"{{company}}"}</code> and it&apos;s filled in for each company.
                </span>
              </div>
              <div className="preview">
                <div className="previewLabel">Preview for {previewCompany}</div>
                {sendChannel === "inmail" && <strong>{renderedSubject}</strong>}
                <p>{renderedMessage}</p>
              </div>
            </div>
          </div>
        </section>

        {/* Step 3 — Find + review + send */}
        <section className="card">
          <div className="cardHead">
            <span className="stepNum">3</span>
            <div>
              <h2>Find people &amp; send outreach</h2>
              <p>Search your companies, approve who you like, then send.</p>
            </div>
          </div>
          <div className="cardBody stack">
            {!connected && (
              <div className="notice">
                <AlertCircle size={16} /> Connect LinkedIn (step 1) before searching.
              </div>
            )}

            <button
              className="btn primary big"
              onClick={discoverProspects}
              disabled={!connected || !hasCompanies || busy}
            >
              {busyAction === "discover" ? <Loader2 className="spin" size={18} /> : <Search size={18} />}
              {busyAction === "discover" ? "Searching…" : "Find people"}
            </button>

            {reviewable && (
              <div className="statRow">
                <Stat label="Found" value={prospects.length} />
                <Stat label="To review" value={counts.pending} tone="amber" />
                <Stat label="Approved" value={counts.approved} tone="green" />
                <Stat label="Sent" value={counts.sent} tone="blue" />
              </div>
            )}

            {reviewable ? (
              <div className="people">
                <div className="peopleHead">
                  <span>{prospects.length} people found</span>
                  {counts.pending > 0 && (
                    <button className="btn ghost sm" onClick={approveAllPending}>
                      <Check size={15} /> Approve all new
                    </button>
                  )}
                </div>
                {prospects.map((prospect) => (
                  <PersonCard
                    key={prospect.id}
                    prospect={prospect}
                    onApprove={() => setProspectStatus(prospect.id, "approved")}
                    onReject={() => setProspectStatus(prospect.id, "rejected")}
                  />
                ))}
              </div>
            ) : (
              <div className="emptyPeople">
                <Search size={22} />
                <strong>No people yet</strong>
                <p>Add companies above, then press &ldquo;Find people&rdquo;. Matches show up here to review.</p>
              </div>
            )}

            {approvedReady > 0 && (
              <div className="sendBar">
                <div className="capField">
                  <label htmlFor="dailyCap">
                    {sendChannel === "inmail" ? "Messages to send" : "Invites to send"}
                  </label>
                  <div className="stepper">
                    <button onClick={() => setDailyCap(Math.max(1, dailyCap - 1))} aria-label="Fewer">
                      −
                    </button>
                    <input
                      id="dailyCap"
                      type="number"
                      min={1}
                      max={100}
                      value={dailyCap}
                      onChange={(event) =>
                        setDailyCap(Math.min(100, Math.max(1, Number(event.target.value) || 1)))
                      }
                    />
                    <button onClick={() => setDailyCap(Math.min(100, dailyCap + 1))} aria-label="More">
                      +
                    </button>
                  </div>
                </div>
                <button
                  className="btn primary big grow"
                  onClick={sendInvites}
                  disabled={!connected || busy || messageInvalid || subjectInvalid}
                >
                  {busyAction === "send" ? <Loader2 className="spin" size={18} /> : <Send size={18} />}
                  Send {Math.min(approvedReady, dailyCap)}{" "}
                  {sendChannel === "inmail"
                    ? Math.min(approvedReady, dailyCap) === 1
                      ? "message"
                      : "messages"
                    : Math.min(approvedReady, dailyCap) === 1
                      ? "invite"
                      : "invites"}
                </button>
              </div>
            )}
          </div>
        </section>

        <section className="activity">
          <div className="activityHead">Recent activity</div>
          <ul className="activityList">
            {activity.map((item, index) => (
              <li key={`${item}-${index}`}>{item}</li>
            ))}
          </ul>
        </section>

        <p className="footNote">
          Tip: outreach goes out one at a time with a short pause between each, so it looks natural.
          A Chrome window opens while it works — that&apos;s normal.
        </p>
      </div>
    </main>
  );
}

function StepChip({ n, label, done, active }: { n: number; label: string; done: boolean; active: boolean }) {
  return (
    <li className={`stepChip ${done ? "done" : active ? "active" : ""}`}>
      <span className="stepDot">{done ? <Check size={13} /> : n}</span>
      {label}
    </li>
  );
}

function Stat({ label, value, tone }: { label: string; value: number; tone?: string }) {
  return (
    <div className={`stat ${tone || ""}`}>
      <strong>{value}</strong>
      <span>{label}</span>
    </div>
  );
}

function FilterRow({
  title,
  values,
  selected,
  onToggle,
}: {
  title: string;
  values: string[];
  selected: string[];
  onToggle: (value: string) => void;
}) {
  return (
    <div className="filterRow">
      <span className="filterTitle">{title}</span>
      <div className="chips">
        {values.map((value) => (
          <button
            key={value}
            className={selected.includes(value) ? "chip on" : "chip"}
            onClick={() => onToggle(value)}
          >
            {selected.includes(value) && <Check size={12} />}
            {value}
          </button>
        ))}
      </div>
    </div>
  );
}

function PersonCard({
  prospect,
  onApprove,
  onReject,
}: {
  prospect: Prospect;
  onApprove: () => void;
  onReject: () => void;
}) {
  const finished = prospect.status === "sent" || prospect.status === "failed" || prospect.status === "skipped";
  return (
    <div className="person">
      <div className="personMain">
        <div className="personName">
          {prospect.name}
          <span className={`badge ${prospect.status}`}>{statusLabels[prospect.status]}</span>
        </div>
        {prospect.title && <div className="personRole">{prospect.title}</div>}
        <div className="personMeta">
          {prospect.company}
          {prospect.location ? ` · ${prospect.location}` : ""}
        </div>
      </div>
      <div className="personActions">
        <a className="iconBtn" href={prospect.profileUrl} target="_blank" rel="noreferrer" aria-label="Open profile">
          <ExternalLink size={16} />
        </a>
        {!finished && (
          <>
            <button
              className={`iconBtn approve ${prospect.status === "approved" ? "active" : ""}`}
              onClick={onApprove}
              aria-label="Approve"
            >
              <Check size={16} />
            </button>
            <button
              className={`iconBtn reject ${prospect.status === "rejected" ? "active" : ""}`}
              onClick={onReject}
              aria-label="Skip"
            >
              <X size={16} />
            </button>
          </>
        )}
      </div>
    </div>
  );
}
