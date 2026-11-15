import { PageShell } from "@/components/page-shell";
import { PageHeader } from "@/components/page-header";

export default function ContributePage() {
  return (
    <PageShell>
      <article className="max-w-4xl mx-auto space-y-24">
        <PageHeader
          kicker="Get Involved"
          title="Contribute"
          description="Add your machine to a coordinator someone you trust runs."
        />

        <section aria-labelledby="contribute-heading" className="space-y-6 pt-6 border-t border-border/40">
          <div className="space-y-2">
            <span className="text-xs font-mono uppercase tracking-wider text-[#D9F99D]">01 // HOW TO START</span>
            <h2 id="contribute-heading" className="text-2xl font-semibold tracking-tight text-foreground">
              Host a node
            </h2>
            <p className="max-w-2xl text-sm leading-relaxed text-muted-foreground">
              There is no public network to join. Public Intelligence is software you run:
              someone you know operates a coordinator, and you add your machine to it. By
              design your node dials out to the coordinator and is served over that
              connection, so nothing should need forwarding on your router. That has not
              yet been tested across a real home NAT: it has only been run on one machine
              and between two machines on the same network.
            </p>
          </div>

          <ol className="max-w-2xl list-decimal space-y-4 pl-5 text-sm leading-relaxed text-muted-foreground">
            <li>
              Install <span className="font-mono text-foreground">Ollama</span> and pull at
              least one model. Your node advertises exactly the models Ollama has.
            </li>
            <li>
              Ask the operator for the coordinator&apos;s address and its fleet token, and
              an invite code if they use them.
            </li>
            <li>
              Clone the repository and run the installer with the fleet token in the
              environment, not on the command line:
              <pre className="mt-2 overflow-x-auto rounded-md border border-border/40 bg-card p-3 font-mono text-xs text-foreground">
{`read -rs -p 'Fleet token: ' NETWORK_AUTH_TOKEN; echo; export NETWORK_AUTH_TOKEN
./install.sh --scheduler-url https://<coordinator> \
  --bootstrap-router tcp/<coordinator>:7447 --start`}
              </pre>
            </li>
            <li>
              Check that it registered:{" "}
              <span className="font-mono text-foreground">
                curl -s http://localhost:8080/health/ready
              </span>
              . If it did not, the answer says why and what to change.
            </li>
            <li>
              Open the dashboard on the same machine to see what your node served and the
              credits it contributed.
            </li>
          </ol>

          <div className="max-w-2xl space-y-2 text-sm leading-relaxed text-muted-foreground">
            <p>
              <strong className="text-foreground">Credits are not redeemable.</strong> They
              are an accounting unit. Nobody pays you for hosting.
            </p>
            <p>
              You are the egress point: what your node generates leaves from your
              connection, and nothing filters it. Read{" "}
              <span className="font-mono text-foreground">docs/OPERATING.md</span> before
              hosting for anyone but yourself. The full path, for operators and developers
              too, is in <span className="font-mono text-foreground">docs/QUICKSTART.md</span>.
            </p>
          </div>
        </section>
      </article>
    </PageShell>
  );
}
