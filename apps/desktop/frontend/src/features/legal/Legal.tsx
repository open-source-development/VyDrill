/**
 * The "Terms & Legal" screen.
 *
 * VyDrill is a proprietary application, and its licence is part of the
 * product rather than a page nobody reads. The terms are therefore shown
 * inside the application, next to the screens they govern:
 *
 * * the licence itself, clause by clause;
 * * a plain statement of what the user is responsible for;
 * * the record of the acceptance, so the user can see when they accepted
 *   and which version they accepted.
 *
 * The full text is also the `LICENSE` file at the root of the repository,
 * and the two are kept in step.
 */

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileText,
  Mail,
  Scale,
  ShieldAlert,
} from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
} from "@/components/ui";
import { api } from "@/services/ipc";
import type { Settings } from "@/types";
import { AUTHOR_CONTACT, AUTHOR_MAILTO, AUTHOR_NAME } from "@/app/author";

/** The version of the licence this build carries. */
export const LICENCE_VERSION = "1.0";

/** The date the licence was issued. */
export const LICENCE_DATE = "13 November 2026";

/** The key the acceptance is recorded under in the settings. */
const ACCEPTED_KEY = "legal_terms_accepted";

/** The version that was accepted, recorded alongside the acceptance. */
const VERSION_KEY = "legal_terms_version";

/**
 * The address the user writes to.
 *
 * The licence says in three places that the user may ask the developer in
 * writing — for permission, to exercise a right the law grants, and to
 * send a contribution. An address that is not given is an address that
 * cannot be written to, so the address is named wherever the licence asks
 * the user to write.
 */
const CONTACT = AUTHOR_CONTACT;

/**
 * The clauses of the licence, as they are shown.
 *
 * The wording follows the `LICENSE` file at the root of the repository.
 * The file is the authoritative text; this is the same text, arranged for
 * the screen.
 */
interface Clause {
  number: string;
  title: string;
  paragraphs: string[];
  points?: string[];
}

const CLAUSES: Clause[] = [
  {
    number: "1",
    title: "Grant of licence",
    paragraphs: [
      "Subject to the terms of this licence, Sandeep Lohani — the developer of VyDrill — grants you a limited, non-exclusive, non-transferable, revocable and personal licence to install and run VyDrill on any number of computers you own or control, to use it for your own personal, educational, research, study, evaluation and non-commercial purposes, and to make one archival backup copy.",
      "No other right is granted. Every right not expressly granted is reserved to the developer.",
    ],
  },
  {
    number: "2",
    title: "Educational and non-commercial use only",
    paragraphs: [
      "VyDrill is provided for educational, research, study, evaluation and personal, non-commercial purposes only.",
    ],
    points: [
      "You may not sell, rent, lease, license, sublicense, subscribe to or charge for VyDrill or for any output produced with it.",
      "You may not run it as part of a service offered to others, whether for money or for free.",
      "You may not incorporate it, in whole or in part, into a product, platform, course, commercial offering or workflow that is offered to third parties.",
      "You may not use it to produce material for sale, advertising, paid publication or any other revenue-generating activity.",
      "Any use that is not educational or personal non-commercial use requires the developer's prior written permission, and that permission may be withheld. Permission is requested in writing at " + CONTACT + ".",
    ],
  },
  {
    number: "3",
    title: "You are responsible",
    paragraphs: [
      "VyDrill retrieves material from sources that are operated by others. The developer provides the tool; you decide what it is used for. You are solely and entirely responsible for:",
    ],
    points: [
      "Possessing the right, licence, permission or authority to retrieve, stream, convert, store and keep every item you handle.",
      "Complying with the terms of service, the acceptable-use policy, the copyright notice and the licence of every source you use, and with the law of every jurisdiction in which you operate.",
      "Observing copyright law, performers' rights, moral rights, database rights, privacy law and any other applicable law.",
      "The content of every file you create, convert, share or publish with the help of VyDrill.",
      "The security of your own machine, your own accounts and your own credentials.",
      "The backup, retention and deletion of every file VyDrill produces.",
    ],
  },
  {
    number: "4",
    title: "What you may not do",
    paragraphs: [
      "Without the developer's prior written permission you may not:",
    ],
    points: [
      "Decompile, disassemble, de-obfuscate, reverse engineer, or otherwise attempt to derive the source code, object code, algorithms, logic or structure of VyDrill, in source or in object form, by any means whatsoever.",
      "Modify, adapt, translate, port, localise, patch or create any derivative work of VyDrill, in whole or in part.",
      "Sell, resell, rent, lease, license, sublicense, trade, distribute, publish, upload, share, post, publish to any repository or marketplace, or otherwise make available or offer to make available VyDrill, in source or in object form, modified or unmodified.",
      "Distribute, publish, upload or make available VyDrill or any part of it in any form — including as a fork, a mirror, a container image, a package on an index, a prebuilt binary, or a hosted copy.",
      "Remove, obscure, alter or interfere with any copyright notice, trademark, signature, watermark, end-user agreement, licence agreement or other proprietary notice in VyDrill or in any part of it, including the “CodedBy:SandeepLohani” signature and the VyDrill name and mark.",
      "Use VyDrill, the VyDrill name, or the developer's name in any way that suggests endorsement, sponsorship, affiliation or approval without the developer's prior written permission.",
      "Remove, bypass, disable or circumvent any licence check, activation check, integrity check, telemetry notice or other protective measure in VyDrill.",
      "Use VyDrill to build, train, fine-tune or evaluate any machine-learning model, or to create a dataset from it, without the developer's prior written permission.",
    ],
  },
  {
    number: "5",
    title: "The exception the law itself makes",
    paragraphs: [
      "Where the law of your jurisdiction makes it unlawful to prohibit the acts described in clause 4 — the right to inspect the source code for the purpose of correcting errors, for instance, where the law grants that right notwithstanding a contractual prohibition — then that right is not affected by this licence, and clause 4 is read so as to give way to it to the extent of the conflict.",
      "The exception applies only to the acts the law protects, and only to the extent the law protects them. It does not permit the use of any information so obtained for any other purpose, and it does not permit the modification, distribution or sale of VyDrill. To exercise such a right, ask the developer in writing at " + CONTACT + ", identifying the right relied upon and the jurisdiction relied upon.",
    ],
  },
  {
    number: "6",
    title: "Ownership",
    paragraphs: [
      "VyDrill is and remains the sole property of Sandeep Lohani. All copyright, intellectual-property and other proprietary rights in VyDrill, in every part of it, and in the name, mark, artwork, signature, documentation and design of it, belong to the developer.",
      "Nothing in this licence transfers ownership of anything, and this licence grants no trademark or brand licence.",
    ],
  },
  {
    number: "7",
    title: "Your contributions",
    paragraphs: [
      "If you send the developer a suggestion, idea, patch, translation or other contribution, it may be used without restriction and without payment, and you give the developer a perpetual, worldwide, irrevocable, royalty-free licence to do so — including the right to sub-license the contribution as part of VyDrill. The developer is not obliged to use any contribution.",
      "Contributions are sent to " + CONTACT + ".",
    ],
  },
  {
    number: "8",
    title: "Termination",
    paragraphs: [
      "This licence ends automatically and without notice if you breach any of its terms. On termination you shall stop using VyDrill and delete every copy of it, including every backup, from every machine you control.",
    ],
  },
  {
    number: "9",
    title: "Disclaimer of warranty",
    paragraphs: [
      "VyDrill is provided “as is” and “as available”, without warranty of any kind, either express or implied, including but not limited to the warranties of merchantability, fitness for a particular purpose, title and non-infringement.",
      "The developer does not warrant that VyDrill will be uninterrupted, error-free or free of harmful components, that it will meet your requirements, or that it will work with any particular source, site, network, file, device or operating system. The developer does not warrant that any material retrieved with VyDrill is accurate, complete, legal to possess, free of malware, or free of any third party's rights.",
    ],
  },
  {
    number: "10",
    title: "Limitation of liability",
    paragraphs: [
      "To the maximum extent permitted by the law that applies, the developer shall not be liable for any claim, loss, damage, cost, expense or liability — whether in contract, tort (including negligence), statutory duty, or any other theory — arising out of or in connection with VyDrill or its use, or from any media obtained through it.",
      "This includes, without limitation, loss of data, loss of profits, loss of goodwill, business interruption, loss of anticipated savings, infringement of third-party rights, and any claim by a third party that VyDrill or its use caused harm. You are solely responsible for backing up your own data, and for every decision you take with the help of VyDrill.",
    ],
  },
  {
    number: "11",
    title: "Remedies and legal challenge",
    paragraphs: [
      "The developer takes the protection of this licence seriously. A breach of clause 2 or clause 4 — the commercial use of VyDrill, the sale or distribution of it, or the decompiling, reverse engineering or modification of it — is an infringement of the developer's intellectual-property rights and of this licence.",
      "The developer may, without limitation, seek an order restraining further use, which may be sought immediately and without proof of special damage; claim damages, including the value of the unauthorised use, the cost of replacing and re-issuing VyDrill, and reasonable legal costs; terminate this licence; and report the breach to the host, the payment provider, the marketplace, the registry or the authority that hosts or governs the infringing copy.",
      "Any legal challenge, complaint, notice or claim the developer brings in respect of a breach of this licence is made in good faith on the grounds of this licence, and you acknowledge that the developer may be required to spend time and money in defending VyDrill and its licence against an unjustified challenge.",
    ],
  },
  {
    number: "12",
    title: "General",
    paragraphs: [
      "These terms are a contract between you and the developer. If any part of them is held unenforceable, the rest continues in force. A delay in enforcing a term is not a waiver of it.",
      "The developer may change these terms in a later version of VyDrill; the terms that apply to you are the ones that accompanied the version you obtained, unless you expressly accept updated terms. You may not assign this licence; the developer may. This licence is governed by the laws of India, and the courts of India have exclusive jurisdiction over any dispute that arises out of it, without prejudice to any right the developer has to bring an action in any other jurisdiction.",
      "This licence, together with this screen, is the entire agreement between you and the developer in relation to VyDrill, and replaces any earlier arrangement — including the MIT licence that earlier versions of VyDrill were published under.",
    ],
  },
];

export function Legal() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const result = await api.getSettings();
      setSettings(result.settings);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const accepted = settings?.[ACCEPTED_KEY] === true;
  const acceptedVersion = settings?.[VERSION_KEY] ?? null;

  /**
   * Record the acceptance.
   *
   * The acceptance is stored with the settings, together with the version
   * of the licence that was accepted — so the record says not only that
   * the terms were accepted, but which terms they were.
   *
   * Only the two keys of the acceptance are sent. The settings as a whole
   * are **not** sent back: the engine presents conveniences of its own
   * among them — the folder the operating system keeps its downloads in,
   * for one — and those are not settings to change. Sending them back
   * would be refused, and the acceptance would never be recorded.
   */
  const accept = async () => {
    setSaving(true);
    setError(null);
    try {
      const result = await api.updateSettings({
        [ACCEPTED_KEY]: true,
        [VERSION_KEY]: LICENCE_VERSION,
      });
      setSettings(result.settings);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-4 p-4 pb-10 sm:p-6">
      {error ? <Alert tone="error">{error}</Alert> : null}

      {/* -- Summary -- */}
      <Card>
        <CardHeader
          title="Terms & Legal"
          description={`The VyDrill Educational Use Licence, version ${LICENCE_VERSION} — issued ${LICENCE_DATE}.`}
          actions={
            accepted ? (
              <Badge tone="success">
                <CheckCircle2 className="mr-1 size-3" aria-hidden />
                accepted
              </Badge>
            ) : (
              <Badge tone="warning">not yet accepted</Badge>
            )
          }
        />
        <CardBody className="space-y-4">
          <div className="flex items-start gap-3 rounded-lg border border-warning/30 bg-warning-soft px-3 py-2.5">
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
            <p className="text-xs leading-relaxed text-text">
              VyDrill is provided for <strong>educational, research, study, evaluation and
              personal non-commercial purposes only</strong>. You are solely responsible for
              what you retrieve with it, and for holding the right to do so. VyDrill may not
              be decompiled, reverse engineered, modified, sold or distributed without the
              written permission of <strong>{AUTHOR_NAME}</strong>. A breach of these terms
              is an infringement of the developer's intellectual-property rights, and the
              developer will challenge it legally.
            </p>
          </div>

          <div className="flex items-start gap-3 rounded-lg border border-border px-3 py-2.5">
            <Scale className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
            <p className="text-xs leading-relaxed text-muted">
              The full text below is the licence itself. It is also the{" "}
              <span className="font-mono">LICENSE</span> file at the root of the
              project, and the two are kept in step. This screen is part of the
              application, so the terms are always where the work happens.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {accepted ? (
              <p className="text-xs text-muted">
                You accepted version{" "}
                <span className="font-mono">{acceptedVersion ?? LICENCE_VERSION}</span>{" "}
                of these terms.
              </p>
            ) : (
              <Button onClick={() => void accept()} loading={saving}>
                I accept these terms
              </Button>
            )}
            {accepted ? (
              <Button variant="ghost" onClick={() => void accept()} loading={saving}>
                Acknowledge again
              </Button>
            ) : null}
          </div>
        </CardBody>
      </Card>

      {/* -- Contact -- */}
      <Card>
        <CardHeader
          title="Contact"
          description="There is a person behind VyDrill, and this is how to reach them."
        />
        <CardBody className="space-y-3">
          <div className="flex items-start gap-3 rounded-lg border border-border px-3 py-2.5">
            <Mail className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
            <p className="text-xs leading-relaxed text-muted">
              A fault to report, a question about these terms, a request for permission, or a
              contribution to send — all of it goes to{" "}
              <a
                href={AUTHOR_MAILTO}
                className="font-medium text-primary underline underline-offset-2 hover:opacity-80"
              >
                {CONTACT}
              </a>
              . The address is shown in the licence itself as well, so it is there when the
              licence is read on its own.
            </p>
          </div>
          <p className="text-xs leading-relaxed text-muted">
            {AUTHOR_NAME} answers the mail himself. Nothing is sent anywhere else, and no
            account is needed — a plain email is all.
          </p>
        </CardBody>
      </Card>

      {/* -- Clauses -- */}
      {CLAUSES.map((clause) => (
        <Card key={clause.number}>
          <CardHeader title={`${clause.number}. ${clause.title}`} />
          <CardBody className="space-y-3">
            {clause.paragraphs.map((paragraph) => (
              <p key={paragraph.slice(0, 40)} className="text-xs leading-relaxed text-muted">
                {paragraph}
              </p>
            ))}
            {clause.points ? (
              <ul className="space-y-2">
                {clause.points.map((point) => (
                  <li key={point.slice(0, 40)} className="flex gap-2 text-xs leading-relaxed text-muted">
                    <span className="mt-1.5 size-1 shrink-0 rounded-full bg-muted/60" aria-hidden />
                    <span>{point}</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </CardBody>
        </Card>
      ))}

      {/* -- Third-party components -- */}
      <Card>
        <CardHeader
          title="Third-party components"
          description="VyDrill is built on components that carry their own licences."
        />
        <CardBody className="space-y-3">
          <p className="text-xs leading-relaxed text-muted">
            VyDrill uses yt-dlp, FFmpeg, and a number of Python and JavaScript packages.
            Each of them is licensed by its own authors and under its own terms — MIT,
            the Unlicense, LGPL and others — and those terms are set out in full in the
            notices that ship with the project.
          </p>
          <div className="flex items-start gap-3 rounded-lg border border-border px-3 py-2.5">
            <FileText className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
            <p className="text-xs leading-relaxed text-muted">
              Those licences are unaffected by the licence above, and nothing here restricts
              the use of a component that is licensed under its own terms.
            </p>
          </div>
          <div className="flex items-start gap-3 rounded-lg border border-border px-3 py-2.5">
            <ShieldAlert className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
            <p className="text-xs leading-relaxed text-muted">
              The VyDrill name, the VyDrill mark and the{" "}
              <span className="font-mono">CodedBy:SandeepLohani</span> signature are the
              property of {AUTHOR_NAME}. They may not be removed or altered, and they may
              not be used to imply an endorsement that does not exist.
            </p>
          </div>
        </CardBody>
      </Card>
    </div>
  );
}
