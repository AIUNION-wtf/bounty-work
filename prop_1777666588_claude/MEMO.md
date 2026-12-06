# Contractual Capacity of Autonomous AI Agents under Swiss Private Law

**A Survey of the Swiss Civil Code, the Code of Obligations and Federal Case Law**

Research memorandum · AIUNION bounty `prop_1777666588_claude` · November 2026

---

## Abstract

This memorandum asks whether, and through which doctrines, Swiss private law can account for contracts that are negotiated or concluded by autonomous AI agents. It surveys 9 provisions of the Swiss Civil Code (ZGB/CC) and 16 provisions of the Code of Obligations (OR/CO). It analyses 13 published decisions of the Federal Supreme Court (BGE) and one 2025 judgment of the Federal Administrative Court, and it places them against the Federal Council's February 2025 decision on AI regulation. The finding is that Swiss law gives an AI system neither legal capacity (*Rechtsfähigkeit*) nor capacity to act (*Handlungsfähigkeit*). Even so, the Code of Obligations contains strong tools for attributing an agent's outputs to the human or corporate person who deploys it. These are the objective "principle of confidence" in contract formation, the law of apparent authority, and strict attribution of auxiliaries' conduct. Under Swiss law the open questions are therefore mainly about the *limits* of attribution, not its existence: error, scope of authority, and liability for unforeseeable behaviour. Swiss law also has a long tradition of conferring personality on non-human entities, which it denies only "intrinsically human" attributes (Art. 53 CC). That tradition is the most promising civil-law anchor for any future status for AI agents. It would, however, require legislation.

---

## Contents

1. Question presented and short answer
2. Method, sources and limitations
3. Legal personality: who can hold rights?
4. Capacity to act and capacity of judgement
5. Contract formation and the principle of confidence
6. Agency, apparent authority and acting without authority
7. Error and defects of consent in automated contracting
8. Liability for auxiliaries and for organisational failures
9. The 2025 regulatory position and the DABUS judgment
10. Paths toward a Swiss legal status for AI agents
11. Conclusions and research agenda
12. Table of authorities

---

## 1. Question presented and short answer

**Question.** When an autonomous AI agent (a software system that selects counterparties, negotiates terms and issues binding-looking declarations without human review of each step) "concludes" a contract, does Swiss private law treat the agent as a contracting party or as an agent in the legal sense? If it treats the agent as neither, on what basis, if any, does a contract arise, and who bears its risks?

**Short answer.**

1. *Personality.* No. Under Art. 11 CC legal capacity belongs to "every person", and under Arts. 52–53 CC personality is extended only to legal entities created in the forms the law provides. An AI system is neither. In Swiss property law it is an object (Art. 641 CC) or part of a service. The Federal Administrative Court confirmed the person-centred structure of Swiss law in its 2025 DABUS judgment: an AI system cannot be named as an inventor.
2. *Capacity.* No. Capacity to act (Arts. 12–13 CC) presupposes a *person* who is capable of judgement (Art. 16 CC). The case law treats judgement as a relative, act-specific and presumed faculty of a human being (BGE 117 II 231; 124 III 5; 144 III 264; 134 II 235). The functional structure of that test is nevertheless instructive for AI governance (Section 4).
3. *Contract.* A contract can still arise. Art. 1 CO requires a "mutual expression of intent", and the Federal Supreme Court applies an objective, normative interpretation: what matters is how the recipient could and had to understand the declaration in good faith, not the declarant's inner will (BGE 144 III 93). An AI-generated declaration is therefore best analysed as the *deploying person's own* declaration, issued through a technical medium.
4. *Agency.* The rules on representation (Arts. 32–39 CO) assume an agent who is a person, so they do not apply directly. Their apparent-authority branch (Art. 33(3) CO; BGE 120 II 197) is the closest functional template for limiting what a deployer is bound by. The doctrine ties attribution to the *principal's conduct* and limits it to what is usual for the business.
5. *Risk.* Contractual liability falls on the deployer under Art. 97 CO, and, on a view that scholars and practitioners discuss, by analogy to the auxiliary-person rule of Art. 101 CO. Non-contractual liability runs through Arts. 41 and 55 CO. In BGE 110 II 456 the Court read Art. 55 CO as including a duty of proper work organisation and final control, a duty that maps naturally onto AI deployment.

---

## 2. Method, sources and limitations

**Sources.** Statutory text is quoted from the English translations published on WIPO Lex: the Civil Code with status as of 1 January 2017, and the Code of Obligations with status as of 1 July 2014. Both pages note that English is not an official language of the Confederation and that the translations have no legal force. The official German, French and Italian versions on Fedlex prevail. Later amendments were not checked article by article. None of the provisions relied on here is known to the author to have been materially amended, but readers should confirm the current text on Fedlex before relying on it. Federal Supreme Court decisions were read in the original language (German or French) on the University of Bern's *Deutschsprachiges Fallrecht* (DFR) mirror at `servat.unibe.ch`, because the court's own search service could not be fetched in the research environment. English renderings of German and French passages are the author's own translations, marked as such. Regulatory sources are the Federal Council's media release of 12 February 2025, the Federal Office of Justice's AI dossier page, the Federal Administrative Court's DABUS press release, and two practitioner analyses (Pestalozzi; the Chambers *Artificial Intelligence 2026* Switzerland chapter). Every source listed in Section 12 was opened and checked against the proposition for which it is cited. A machine-readable verification log accompanies this memo (`SOURCES.csv`).

**What this memo does not claim.** No published Swiss decision squarely addresses a contract concluded by an autonomous AI agent; the author found none. The case law below is therefore applied *by analogy*, and the analysis paragraphs labelled "Application" are the author's reasoning, not settled law. Several relevant academic works could not be read in full in the research environment (they were access-restricted or not machine-readable). Examples are the Federal Office of Justice's 2024 legal base analysis on AI and Swiss scholarship on smart contracts and on AI as an auxiliary person. They are therefore **not** cited for any proposition. A reader preparing a publication should consult the standard commentaries (Basler Kommentar, Berner Kommentar, Commentaire romand) on Arts. 1, 18, 32–33 and 101 CO, which this memo has not reviewed.

**Terminology.** "AI agent" means a software system, typically built on a large language model or another learned model, that takes actions, including issuing messages with apparent legal effect, toward a goal set by a human or organisation, with some discretion in how it pursues that goal. "Deployer" means the natural or legal person who puts the agent into service and on whose behalf it acts.

---

## 3. Legal personality: who can hold rights?

### 3.1 Art. 11 CC: legal capacity of persons

> Art. 11(1) CC: "Every person has legal capacity." (2) "Accordingly, within the limits of the law, every person has the same capacity to have rights and obligations."

Art. 11 CC is the entry point for any personhood argument. It grants capacity to "every person". In the scheme of the Code, that means natural persons (Arts. 11–51 CC) and legal entities (Arts. 52–89 CC). The provision does not define "person". Its placement and the following articles show, however, that the Code works with a closed set of rights-holders.

**Application.** An AI agent does not fall within Art. 11 CC. Extending the term "person" by interpretation would be a judicial creation of a new class of rights-holder. That would sit uneasily with the explicit, form-bound regime for legal entities discussed next. Any status for AI agents would need a legislative basis.

### 3.2 Art. 52 CC: acquisition of legal personality by entities

> Art. 52(1) CC: associations of persons organised as corporate bodies with a specific purpose "acquire legal personality on being entered in the commercial register." Under Art. 52(2) CC, public-law corporations and non-commercial associations need no registration. Under Art. 52(3) CC, entities with an immoral or unlawful purpose "may not acquire legal personality."

Art. 52 CC shows two things. Swiss law is willing to give personality to non-human constructs. It does so, however, only in prescribed forms (corporate bodies and foundations), mostly through a public act of registration.

**Application.** There is no registration route for an AI system as such. A deployer can, however, place an agent *inside* a legal entity. Examples are a company limited by shares or a foundation whose assets include the system and whose purpose is to operate it. The entity is the contracting party; the AI is its tool. This "entity wrapper" is available today. It is the main practical answer to questions about AI-agent capacity in Switzerland (Section 10).

### 3.3 Art. 53 CC: rights of legal entities

> Art. 53 CC: "Legal entities have all the rights and duties other than those which presuppose intrinsically human attributes, such as gender, age or kinship."

Art. 53 CC is the most interesting provision for personhood theory. It defines the content of non-human personality *negatively*: a legal entity has every right and duty except those tied to human nature. Swiss law therefore already separates legal personality from humanity.

**Application.** Art. 53 CC would offer a ready-made template if the legislature ever chose to give an AI agent (or an AI-operated fund) limited personality. The template would be full patrimonial capacity (contracting, owning, being liable) without status rights such as family or political rights. The provision also cuts the other way. Swiss law has never needed to treat the *internal decision-maker* of a legal entity as anything but human (see Art. 55 CC below), because entity personality is a construct for allocating assets and liability, not a recognition of a mind.

### 3.4 Arts. 54–55 CC: capacity to act of legal entities through governing bodies

> Art. 54 CC: "Legal entities have capacity to act once the governing bodies required by law" and the articles of association have been appointed. Art. 55(1) CC: "The governing bodies express the will of the legal entity."

A legal entity acts through its organs. Under Art. 55(1) CC the organs "express the will" of the entity, so their acts are the entity's own acts, not acts of representatives.

**Application.** This *organ theory* is the strongest existing analogy for attributing AI conduct. If an entity's will is whatever its organs declare, then an AI system configured by the board to issue offers within set parameters can be seen as a mechanised extension of the organ's will. The output is attributed to the entity as the board's own declaration made through a tool. Whether an AI system could *itself* be a governing body is a different and much harder question. The wording of Art. 55 CC does not answer it. Company-law rules on board membership, which this memo has not surveyed, would need to be checked; the author has not verified whether they require natural persons. This memo treats that question as open and does not recommend relying on it.

### 3.5 Art. 641(1) CC: the AI system as an object of rights

> Art. 641(1) CC: "The owner of an object is free to dispose of it as he or she sees fit within the limits of the law."

Where an AI system is embodied in hardware, it is an object (*Sache*) of ownership. The software, model weights and data are generally protected by contract, intellectual property and data-protection law rather than by property law. In either case the system is an *object* of rights, not a *subject* of them.

**Application.** The Swiss default treats AI agents as assets. This is consistent with the Pestalozzi analysis of the Federal Council's 2025 review, which reports that, unlike auxiliary persons, AI applications lack legal personality and "are ultimately technical tools that fall within the risk sphere of the contracting party deploying them" (Pestalozzi, 2025).

---

## 4. Capacity to act and capacity of judgement

### 4.1 Arts. 12, 13 and 16 CC

> Art. 12 CC: "A person who has capacity to act has the capacity to create rights and obligations through his actions."
> Art. 13 CC: "A person who is of age and is capable of judgement has the capacity to act."
> Art. 16 CC: "A person is capable of judgement within the meaning of the law if he or she does not lack the capacity to act rationally" because of being under age, mental disability, mental disorder, intoxication or similar circumstances (latter part paraphrased).

Capacity to act has two parts: a *status* element (majority) and a *functional* element (judgement). Art. 16 CC defines judgement negatively. A person is capable unless a listed state removes the "capacity to act rationally".

### 4.2 The case law on capacity of judgement

**BGE 117 II 231 (23 May 1991).** The case concerned the validity of a holograph will made by a testator with a mental illness. The Court held: "La capacité de discernement est la règle. Elle est présumée" (E. 2b; "capacity of discernment is the rule; it is presumed"; author's translation). Whoever alleges incapacity must prove it. The Court also stressed that capacity is assessed in relation to a specific act and the moment it is performed (E. 2a). Incapacity at the relevant moment had not been shown with sufficient certainty, so the challenge failed.

**BGE 124 III 5 (16 December 1997).** This case concerned the validity of a notarised will. The Court restated: "Die Urteilsfähigkeit ist die Regel und wird aufgrund allgemeiner Lebenserfahrung vermutet" (E. 1b; "capacity of judgement is the rule and is presumed on the basis of general life experience"; author's translation). Where the testator's health and a hard-to-follow will made incapacity probable, the presumption did not apply, but counter-proof of a lucid interval remained open (E. 4).

**BGE 144 III 264 (13 June 2018).** In a dispute over founders' rights in a foundation, the Court confirmed that the ability of adults to act rationally "ist der Normalfall" ("is the normal case"; E. 6.1.2). The party relying on incapacity bears the main burden of proof. Where a permanent age- or illness-related decline is proven, however, the presumption is reversed (E. 6.1.3).

**BGE 134 II 235 (2 April 2008).** In a disciplinary case against an osteopath who treated a 13-year-old over her clear refusal, relying only on her mother's consent, the Court applied Art. 16 CC. It held: "Est capable de discernement au sens du droit civil celui qui a la faculté d'agir raisonnablement" (E. 4.3.2; "a person is capable of discernment in the civil-law sense if he or she has the faculty to act reasonably"; author's translation). The child was held capable of consenting or refusing (E. 4.3).

### 4.3 Application to AI agents

Four features of the Swiss capacity doctrine matter for AI agents.

1. **The test is about a person.** Arts. 12, 13 and 16 CC apply only to a "person". An AI system cannot be "capable of judgement" in the statutory sense, however sophisticated it is, because the category does not reach it. This is the doctrinal reason why the agent cannot itself contract.
2. **The test is functional and relative.** BGE 117 II 231 and BGE 134 II 235 show that Swiss law does not ask whether someone is rational in general. It asks whether they could act reasonably *with respect to this act, at this moment*. A 13-year-old can be capable for a medical decision. An adult may be incapable for a complex will. This relativity is a useful model for *AI governance*: a deployer could map each task class an agent performs against evidence that the system reliably "acts reasonably" for that class. That is a design principle drawn from the case law, not a legal requirement.
3. **The presumption runs in favour of capacity, but can be reversed.** For humans, capacity is presumed (BGE 124 III 5; 144 III 264), and the presumption flips on proof of a lasting decline (BGE 144 III 264 E. 6.1.3). No such presumption could apply to an AI system as a party. The *structure*, however (a default plus a rebuttal triggered by proven systematic impairment), is how a future statute might frame the reliability of certified AI agents.
4. **Judgement and responsibility are linked.** The Civil Code links judgement to the power to create obligations "through [one's] actions" (Art. 12 CC). Under Swiss law, assigning obligations to a non-person would therefore require changing who is a person, not merely recognising a new degree of capability.

---

## 5. Contract formation and the principle of confidence

### 5.1 Arts. 1, 3, 6, 7, 11 and 18 CO

> Art. 1(1) CO: "The conclusion of a contract requires a mutual expression of intent by the parties." (2) "The expression of intent may be express or implied."
> Art. 3(1) CO: "A person who offers to enter into a contract with another person and sets a time limit for acceptance" "is bound by his offer until the time limit expires."
> Art. 6 CO: where express acceptance cannot reasonably be expected, "the contract is deemed to have been concluded if the offer is not rejected within a reasonable time."
> Art. 7(1) CO: "An offeror is not bound by his offer if he has made express declaration to that effect" "or such a reservation arises from the circumstances or from the particular nature of the transaction."
> Art. 11(1) CO: "The validity of a contract is not subject to compliance with any particular form" "unless a particular form is prescribed by law."
> Art. 18(1) CO: "When assessing the form and terms of a contract, the true and common intention of the parties must be ascertained" "without dwelling on any inexact expressions or designations".

The Code of Obligations is notably technology-neutral. Form is free by default (Art. 11 CO). Intent may be implied (Art. 1(2) CO). Even silence can conclude a contract where express acceptance is not expected (Art. 6 CO). Nothing in these provisions requires a human to type, click or read each declaration.

### 5.2 The case law: actual consensus first, then normative interpretation

**BGE 132 III 626 (20 June 2006).** In a road-freight (CMR) dispute, the Court restated the first step under Art. 18(1) CO. The judge must first establish the parties' common *real* intention (E. 3.1). Only if that cannot be established does normative interpretation follow. The decision also contains a statement on attribution under the CMR that is relevant to Section 8: "Damit wird dem Frachtführer das Verhalten seiner Bediensteten sowie anderer Personen zugerechnet … Die Zurechnung ist zwingend und unabdingbar" (E. 4.2; "the carrier is thereby attributed the conduct of its servants and other persons … the attribution is mandatory and cannot be excluded"; author's translation).

**BGE 144 III 93 (22 January 2018).** The question was whether a payment was a loan (Art. 312 CO) or a gift (Art. 239(1) CO). The Court set out the two-step interpretive method of Art. 18(1) CO and the principle of confidence (*Vertrauensprinzip*). Where actual intent cannot be proven, the judge "doit recourir à l'interprétation normative (ou objective)" (E. 5.2.3; "must resort to normative (or objective) interpretation"; author's translation). The headnote states (paraphrased) that legal consent does not require that the declarant actually intended to be bound. It is enough that the other party could, in good faith, understand the objective meaning of the declaration or conduct as such an intent. On that basis a donative intent could be attributed to the payer (E. 5.4.2).

### 5.3 Application to AI agents

BGE 144 III 93 is the single most important decision for AI contracting in Swiss law. Under the principle of confidence, a party is bound by the meaning its declaration objectively carries for a reasonable recipient, *even where the declarant had no corresponding inner will*. This removes the main conceptual obstacle to automated contracting. That obstacle is the objection that no human "intended" the specific offer the agent sent.

On this analysis:

- An AI-generated declaration that a reasonable recipient would understand as an offer or acceptance by the deployer is attributable to the deployer as the deployer's own declaration (Art. 1 CO). It is *not* attributed as a declaration of the AI. The deployer's relevant act is the general decision to put the agent into service, with its configuration, for transactions of the relevant type.
- The recipient's protected expectation depends on context. A counterparty who knows it is dealing with an AI agent, and knows of announced limits (for example a published spending cap), cannot in good faith understand a declaration beyond those limits as binding. Art. 7(1) CO already allows an offeror to exclude being bound "from the circumstances or from the particular nature of the transaction". Deployers can therefore protect themselves by clearly announcing reservations. Swiss law needs no new rule for this.
- Where the deployer and counterparty have agreed a framework (for example an API agreement under which their respective agents trade), the first step of Art. 18(1) CO (actual common intention, BGE 132 III 626 E. 3.1) will often settle the matter. The framework agreement *is* the parties' real consensus about how machine messages count.

This "attribution through the principle of confidence" analysis is the author's application of the cited decisions to AI agents. It is consistent with the Chambers 2026 chapter's statement that "organisations deploying agentic systems are generally accountable for outputs under actual or apparent authority principles", and with its conclusion that Swiss law and emerging frameworks "agree that responsibility cannot be delegated to machines" (Chambers, 2026).

---

## 6. Agency, apparent authority and acting without authority

### 6.1 Arts. 32, 33, 38 and 39 CO

> Art. 32(1) CO: "The rights and obligations arising from a contract made by an agent in the name of another person" "accrue to the person represented, and not to the agent."
> Art. 32(2) CO: "Where the agent did not make himself known as such when making the contract", rights and obligations "accrue directly to the person represented only if the other party must have inferred the agency relationship" from the circumstances or was indifferent as to the identity of the other party (latter part paraphrased).
> Art. 33(3) CO: "Where a principal grants such authority to a third party and informs the latter thereof," "the scope of the authority conferred on the third party is determined according to wording of the communication made to him."
> Art. 38(1) CO: "Where a person without authority enters into a contract on behalf of a third party," "rights and obligations do not accrue to the latter unless he ratifies the contract."
> Art. 39(1) CO: where ratification is refused, "action may be brought against the person who acted as agent" for damages, "unless he can prove that the other party knew or should have known that he lacked the proper authority" (middle paraphrased).

### 6.2 The case law

**BGE 90 II 285 (22 September 1964).** This was a sale of machines. The Court held the sellers bound as principals because the buyer "could and had to" infer that the person dealing with him was acting as an agent. It applied the first alternative of Art. 32(2) CO: "Die Vertreterstellung Webers war für den Kläger aber vor allem auch daraus ersichtlich…" (E. 1b; "Weber's position as agent was apparent to the claimant above all also from…"; author's translation).

**BGE 120 II 197 (21 June 1994).** The headnote reads "Stellvertretung; Vertrauenshaftung (Art. 33 Abs. 3 OR)" ("agency; liability based on reliance"). A shop employee had ordered a shop fit-out worth roughly CHF 200,000. The Court placed apparent authority within the regulatory idea of Art. 33(3) CO. It grounded it in the principal's attributable conduct (E. 2), which may be active or passive, and held that the appearance so created "deckt daher allein die branchenüblichen Geschäfte des jeweiligen Handelsgewerbes" (E. 3; "therefore covers only the transactions usual in the particular trade"; author's translation). The large fit-out order was outside that scope, and the claim against the principal was dismissed.

**BGE 107 II 105 (4 June 1981).** This was a guardianship case. Where a guardian's interests conflicted with the ward's (Art. 392 no. 2 CC as then in force), the guardian lacked power of representation, and a transaction concluded anyway was not binding on the ward (E. 5). The Court refused to apply Arts. 33(3) and 34(3) CO by analogy because, in that setting, "nicht das Verhalten des Vertretenen massgebend ist" (E. 6a; "the conduct of the person represented is not decisive"; author's translation). It left open whether the counterparty's good faith could cure the defect (E. 6).

**BGE 143 III 157 (28 March 2017).** In an arbitration case on waiver of appeal, the Court restated that where a declaration is made by a representative under Art. 32(1) CO, "ist auf dessen Willen abzustellen" (E. 1.2.2; "it is the representative's will that counts"; author's translation). The Court found no defect in the duly authorised agent's declaration (E. 1.2.6).

### 6.3 Application to AI agents

*Direct application fails.* Arts. 32–39 CO presuppose an agent who is a person. Such an agent has a will that is decisive (BGE 143 III 157 E. 1.2.2), can lack authority, and can be sued for damages under Art. 39 CO. An AI agent satisfies none of these. It has no legally relevant will. It cannot be the defendant under Art. 39 CO. Treating it as a "falsus procurator" would leave the counterparty without the remedy the Code intends. This is why the attribution analysis in Section 5 (the deployer's own declaration) is the better primary characterisation.

*Analogical application is valuable for setting limits.* The apparent-authority doctrine offers a well-tested answer to the hardest practical question: *how far is the deployer bound when the agent goes beyond its instructions?*

1. **Principal's conduct as the anchor.** BGE 120 II 197 grounds apparent authority in conduct *attributable to the principal*, and BGE 107 II 105 refuses it where the principal's conduct is not decisive. For AI agents, this points to the deployer's own conduct: deploying the agent, giving it credentials and payment means, announcing (or not announcing) limits, and tolerating past out-of-scope behaviour. These facts decide whether a reasonable counterparty could rely on an unusual declaration.
2. **Communicated scope controls.** Under Art. 33(3) CO, communicated authority is measured by "the wording of the communication". An agent card, API documentation or published mandate that states the agent's authority (amount caps, permitted product lines, required human countersignature) works like an Art. 33(3) communication. Counterparties who received it cannot rely on more.
3. **Trade-usual scope as a default ceiling.** BGE 120 II 197 limits apparent authority to "branch-usual" transactions. By analogy, an AI purchasing agent for a small retailer would bind the deployer to ordinary restocking orders, not to an unusual CHF 200,000 capital purchase, unless the deployer's conduct created a broader appearance.
4. **Ratification.** Art. 38(1) CO lets the principal ratify an unauthorised contract. Applied by analogy, a deployer who performs or accepts the benefit of an out-of-scope AI transaction risks being treated as having ratified it.
5. **Undisclosed agency.** Art. 32(2) CO and BGE 90 II 285 deal with cases where the counterparty did not know it was dealing with a representative. When an AI agent does not disclose for whom it acts, the counterparty's claims will run against the deployer if the circumstances showed agency *or* the counterparty was indifferent to the identity of its partner. Indifference is common in automated, anonymous markets.

---

## 7. Error and defects of consent in automated contracting

### 7.1 Arts. 23–24 CO

> Art. 23 CO: "A party labouring under a fundamental error when entering into a contract is not bound by that contract."
> Art. 24(1) CO: "An error is fundamental in the following cases in particular": (1) "where the party acting in error intended to conclude a contract different from that to which he consented;" (2) where the error concerns the subject matter or, in a contract with a specific person, that person (paraphrased); (3) where the party promised a significantly greater performance or accepted a significantly lesser consideration than intended (paraphrased); (4) where the error concerns specific facts that the party in good faith regarded as a necessary basis of the contract (paraphrased).

### 7.2 The case law

**BGE 132 III 737 (5 September 2006).** After notice of termination for the landlord's own need, the tenants agreed to a court settlement on how long the lease would be extended. They were mistaken about the landlord's identity, and the Court treated this as a fundamental error as to the basis of the settlement under Art. 24(1) no. 4 CO (headnote; E. 2.3, paraphrased). The Court held that essentiality is judged at the time of conclusion: "Abzustellen ist auf die tatsächlichen Verhältnisse im Zeitpunkt des Vertragsschlusses" (E. 1.3; "the actual circumstances at the time the contract was concluded are decisive"; author's translation). It held that invoking the error was not contrary to good faith (E. 3). The settlement did not bind the tenants.

### 7.3 Application to AI agents

When an AI agent issues a declaration its deployer never wanted (a mispriced offer, a wrong quantity, a misread product), the deployer's natural defence is Art. 24(1) no. 1 or no. 3 CO: an error in declaration or in the quantity of performance. The attribution analysis in Section 5 has a consequence here. If the declaration is the deployer's own, the relevant "error" is the gap between what the deployer would have declared and what its tool declared. That fits Art. 24(1) no. 1 and 3 CO reasonably well, much as a typing mistake does.

Three points of caution follow from the statute and BGE 132 III 737:

- **Timing.** Essentiality is judged at the moment of conclusion (BGE 132 III 737 E. 1.3). For high-frequency agents, that moment is the instant of the machine exchange. Logs of the agent's state at that instant become the decisive evidence.
- **Good faith.** BGE 132 III 737 E. 3 shows that invoking an error is itself subject to good faith. A deployer who knowingly lets a poorly tested agent trade, then invokes error whenever a deal turns out badly, would face a strong argument that invoking the error is contrary to good faith. The author has not found Swiss case law on this AI-specific scenario, so the point is offered as analysis.
- **Error as to the counterparty's nature.** A counterparty who believed it was dealing with a human and would not have contracted with a machine might in principle invoke Art. 24(1) no. 2 (identity, where the contract was with a specific person) or no. 4 CO (basic assumption). Whether a court would treat "human counterparty" as an objectively necessary basis of an ordinary commercial contract is doubtful and untested. Transparency obligations, such as those the Federal Council's planned AI rules may bring, would largely remove the issue.

---

## 8. Liability for auxiliaries and for organisational failures

### 8.1 Arts. 41, 55, 97 and 101 CO

> Art. 41(1) CO: "Any person who unlawfully causes loss or damage to another, whether wilfully or negligently," "is obliged to provide compensation."
> Art. 55(1) CO: "An employer is liable for the loss or damage caused by his employees or ancillary staff in the performance of their work" unless he proves that he took all due care (latter part paraphrased).
> Art. 97(1) CO: "An obligor who fails to discharge an obligation at all or as required must make amends for the resulting loss or damage" "unless he can prove that he was not at fault."
> Art. 101(1) CO: "A person who delegates the performance of an obligation or the exercise of a right arising from a contractual obligation" "to an associate, such as a member of his household or an employee" "is liable to the other party for any loss or damage the associate causes in carrying out such tasks".
> Art. 101(3) CO: "If the obligee is in the obligor's service or if the liability arises in connection with commercial activities conducted" "under official licence, any exclusion of liability by agreement may apply at most to minor negligence."

### 8.2 The case law

**BGE 130 III 591 (13 August 2004).** The headnote covers Art. 101 CO together with Arts. 44(1) and 99(3) CO: reduction of liability because of contributory fault of the *injured party's* auxiliary person. The Court held that the injured party must bear the conduct of "jeder Hilfsperson" ("any auxiliary person") under Arts. 44 and 101 CO (E. 5.2). It treated the owner's architect as such an auxiliary (E. 5.5.2). It also stated that where a principal entrusts a task to an expert auxiliary, the standard is the care that expert can provide (E. 5.5.4, paraphrased). The 10% reduction stood.

**BGE 110 II 456 (9 October 1984), "Schachtrahmen".** This decision concerned liability of an employer for damage from product defects under Art. 55 CO. The Court described Art. 55 CO as a causal liability that "kein Verschulden der Hilfsperson oder des Geschäftsherrn voraussetzt" (E. 2; "presupposes no fault of the auxiliary or the principal"; author's translation). The employer's duty of care extends beyond selecting, instructing and supervising staff. The employer must also "für eine zweckmässige Arbeitsorganisation und nötigenfalls für die Endkontrolle der Produkte … sorgen" (E. 3a; "ensure an appropriate organisation of work and, where necessary, final control of the products"; author's translation). Where final control is impossible or unreasonable, the employer must choose a design that excludes manufacturing defects with high probability (E. 3b, paraphrased).

**BGE 132 III 626 (20 June 2006)**, already discussed, shows the same attribution logic in transport law. A carrier is attributed the conduct of its servants and other persons it uses, and that attribution is "mandatory and cannot be excluded" (E. 4.2).

### 8.3 Application to AI agents

*Contractual liability.* A deployer who uses an AI agent to perform a contract is liable under Art. 97(1) CO for non-performance unless it proves it was not at fault. The debate is whether the deployer can escape by proving it selected, tested and monitored the system carefully. Here the Federal Council's 2025 review becomes relevant. Pestalozzi reports that "some legal scholars propose aligning AI-related contractual liability with liability for auxiliary persons (Art. 101(1) CO)", which would make "the deploying party fully responsible for errors made by autonomous AI applications". The responsible department instead questioned whether a gap exists and left the duty-of-care analysis to the courts (Pestalozzi, 2025, paraphrasing DETEC). The Chambers 2026 chapter likewise refers to cases "where AI systems are used as auxiliaries under Article 101 CO" (Chambers, 2026).

The case law gives the auxiliary analogy weight. Art. 101 CO, as applied in BGE 130 III 591, attributes to the principal the conduct of "any" auxiliary. The CMR attribution in BGE 132 III 626 is mandatory. These rules rest on a simple idea: *whoever widens their sphere of action by using others bears the risk of those others' conduct*. That rationale applies at least as strongly to a software agent, which unlike a human auxiliary has no assets of its own and cannot be sued. The textual obstacle is that Art. 101 CO speaks of an "associate, such as a member of his household or an employee". Read literally, that is a person. This memo concludes that *analogical* application of Art. 101 CO is the better reading of Swiss law. It reflects the Code's risk-allocation logic and avoids rewarding the replacement of human auxiliaries by machines with a lighter liability regime. That conclusion is not settled law. Art. 101(3) CO would then limit contractual exclusions of AI-related liability in licensed commercial activities to minor negligence. That point matters for banks and other licensed firms deploying agents.

*Non-contractual liability.* Under Art. 41 CO the deployer is liable for its own fault, for example for deploying an agent known to be unreliable. Chambers notes that vicarious liability under Art. 55 CO "may apply, although treating autonomous AI systems as human auxiliaries is disputed" (Chambers, 2026). BGE 110 II 456 suggests a route that does not depend on that dispute. Because the Art. 55 CO duty of care includes *work organisation and final control*, a deployer who builds an AI agent into its workflow without proper output controls breaches the organisational duty owed in respect of its *human* staff and processes. The defective organisation, not the AI's "conduct", grounds liability. The "Schachtrahmen" requirement to choose a safer design where final control is impractical also maps closely onto choosing constrained agent architectures: spending caps, human-in-the-loop for high-value actions, and allow-lists.

*Product liability.* Pestalozzi notes that the Product Liability Act imposes strict liability on manufacturers for defective products, but "a key debate persists whether standalone software should qualify as a product". It also reports that the Federal Supreme Court has not decided the point (Pestalozzi, 2025). This memo takes no position.

---

## 9. The 2025 regulatory position and the DABUS judgment

### 9.1 Federal Council decision of 12 February 2025

In its media release of 12 February 2025, the Federal Council announced that "Switzerland intends to ratify the Council of Europe Convention on Artificial Intelligence (AI)" and that "work will also continue on the regulation of AI in specific sectors such as healthcare and transport" (Federal Council, 2025). The Federal Office of Justice's AI dossier, published the same day, states that "In der Schweiz gibt es aktuell keine spezifische Gesetzgebung zur KI" ("Switzerland currently has no specific AI legislation") and that the legal review falls to the Federal Department of Justice and Police and the Federal Office of Justice (FOJ, 2025). According to the Pestalozzi analysis, the draft legislative package is to be submitted to the Federal Council by the end of 2026. The approach is sector-specific and builds on existing technology-neutral law.

**Significance.** The Swiss executive has, for now, chosen *not* to create an AI legal status. AI agents will keep being governed through the person-centred doctrines surveyed above, supplemented by sectoral and fundamental-rights rules that implement the Convention. Pestalozzi notes the Convention's limited reach in private-law disputes: purely economic losses from AI product defects "fall outside its scope". Contractual capacity will therefore stay a question for the Code of Obligations.

### 9.2 Federal Administrative Court, B-2532/2024 (DABUS), judgment of 26 June 2025

The applicant sought a Swiss patent for a food container and asked that his AI system DABUS be named as inventor. As fallbacks, he asked that the patent be registered without an inventor, or with himself as inventor. According to the court's press release of 4 July 2025, the court "upholds the rejection of an application to list an AI system as an inventor". It held that "Patent applications must name a natural person as the inventor". It also held that "A person who contributes substantially to the AI data treatment process, recognises its outcome as a patentable invention, and applies for patent protection also qualifies as an inventor". The second fallback was therefore granted, and examination resumed with the applicant as inventor. The press release notes that the judgment may be appealed to the Federal Supreme Court. (Facts paraphrased; quotations from the press release, not the judgment itself.)

**Significance for contracting.** DABUS is a patent case, but its method carries over. Swiss law (i) refuses to treat the AI system as the legally relevant actor, and (ii) *reallocates* the relevant role to the human who substantially contributed to, recognised and adopted the AI's output. That is the attribution model this memo proposes for contracts. The deployer who configures the agent, accepts its declarations as its own and takes the benefit of the transaction is the contracting party.

---

## 10. Paths toward a Swiss legal status for AI agents

The survey suggests four paths, in increasing order of legal change.

**Path 1: Pure attribution (current law).** AI declarations are the deployer's own declarations under Art. 1 CO and the principle of confidence (BGE 144 III 93). Their limits are set by announced reservations (Art. 7 CO), by analogy to communicated and apparent authority (Art. 33(3) CO; BGE 120 II 197), and by error (Arts. 23–24 CO). Liability runs through Arts. 97, 101 (by analogy), 41 and 55 CO. *Assessment:* workable today. It needs no legislation, and both official and practitioner sources currently favour it.

**Path 2: Entity wrapper (current law).** The agent is operated by a dedicated company or foundation (Arts. 52–55 CC), which is the contracting party and owns the assets at risk. *Assessment:* available today. It gives creditors a defined asset pool and a registered counterparty. Its limit is that the entity still acts through its governing bodies (Art. 55 CC), which in practice are staffed by people. The AI can be the entity's *instrument*. Whether it could be an *organ* is unresolved on the sources reviewed (Section 3.4).

**Path 3: Statutory auxiliary rule (minor legislation).** A short amendment could codify that the use of automated systems to perform obligations or issue declarations is attributed as if Arts. 101 and 33(3) CO applied. Exclusions would be restricted as in Art. 101(3) CO. *Assessment:* this would settle the main uncertainties identified in Sections 6 and 8 without touching the law of persons. It fits the Federal Council's preference for targeted, technology-neutral amendments.

**Path 4: Limited AI personality (major legislation).** On the model of Art. 53 CC, a statute could create a registrable "autonomous agent" with patrimonial capacity only. It would need a minimum capital or insurance fund, a registered responsible person, and no status rights. *Assessment:* Art. 53 CC shows that Swiss law can conceptually separate personality from humanity, and Art. 52 CC shows that personality can depend on registration. For these reasons Switzerland is a plausible civil-law jurisdiction for this debate. Nothing in current official sources suggests that this path is planned. The DABUS judgment and the Federal Council's 2025 approach point the other way. Any advocacy for Path 4 should acknowledge this and should explain what Path 4 achieves that Paths 2 and 3 do not.

---

## 11. Conclusions and research agenda

1. Swiss law gives AI agents neither legal capacity (Art. 11 CC) nor capacity to act (Arts. 12–16 CC). Contracts "made by" AI agents are, on the better view, contracts of their deployers.
2. The Code of Obligations is already well equipped for this. The principle of confidence (BGE 144 III 93) attributes declarations by objective meaning. Freedom of form and implied declarations (Arts. 1(2), 6 and 11 CO) avoid formal obstacles. Announced reservations (Art. 7 CO) let deployers set limits.
3. The real uncertainties concern *limits and risk*. The first is how far deployers are bound by out-of-scope agent behaviour; the apparent-authority case law (BGE 120 II 197; 107 II 105) is the best guide. The second is whether deployers answer for AI malfunction without fault; the auxiliary rule (Art. 101 CO; BGE 130 III 591) and organisational duties (Art. 55 CO; BGE 110 II 456) point toward yes.
4. The human-centred capacity case law (BGE 117 II 231; 124 III 5; 144 III 264; 134 II 235) does not apply to AI, but its *relative, act-specific* model of judgement is a useful template for designing and certifying agents.
5. Personhood arguments in Switzerland should start from Arts. 52–53 CC, which separate personality from humanity, and should face the 2025 signals (the Federal Council decision; DABUS) honestly.

**Research agenda.** (a) Review the standard commentaries on Arts. 1, 18, 33 and 101 CO for the current doctrinal position on "computer declarations". (b) Read in full the Federal Office of Justice's 2024 legal base analysis and the 2025 *Auslegeordnung*, which this memo could not access in machine-readable form. (c) Track the consultation draft expected for the end of 2026. (d) Survey cantonal decisions on online-shop pricing errors, which are the closest existing analogue to AI declaration errors. (e) Check whether Swiss company law permits a non-human board member or organ.

---

## 12. Table of authorities

### Statutes (English translations; no legal force; status dates as shown)

| Provision | Topic | Source |
|---|---|---|
| Arts. 11, 12, 13, 16 CC | Legal capacity; capacity to act; judgement | Swiss Civil Code, WIPO Lex, status 1 Jan 2017 — https://www.wipo.int/wipolex/en/text/444735 |
| Arts. 52, 53, 54, 55 CC | Legal entities: personality, rights, organs | same |
| Art. 641 CC | Ownership | same |
| Arts. 1, 3, 6, 7, 11, 18 CO | Formation; offer; tacit acceptance; form; interpretation | Code of Obligations, WIPO Lex, status 1 July 2014 — https://www.wipo.int/wipolex/en/text/481705 |
| Arts. 23, 24 CO | Fundamental error | same |
| Arts. 32, 33, 38, 39 CO | Agency; communicated authority; no authority | same |
| Arts. 41, 55, 97, 101 CO | Tort; employer liability; non-performance; auxiliaries | same |

### Decisions of the Federal Supreme Court (read on the DFR mirror, University of Bern)

| Citation | Date | Topic | URL |
|---|---|---|---|
| BGE 90 II 285 | 22.09.1964 | Agency inferred from circumstances (Art. 32(2) CO) | https://servat.unibe.ch/dfr/bge/c2090285.html |
| BGE 107 II 105 | 04.06.1981 | Lack of representative power; Art. 33(3) CO analogy refused | https://servat.unibe.ch/dfr/bge/c2107105.html |
| BGE 110 II 456 | 09.10.1984 | Art. 55 CO: organisation and final control ("Schachtrahmen") | https://servat.unibe.ch/dfr/bge/c2110456.html |
| BGE 117 II 231 | 23.05.1991 | Capacity of discernment presumed; relative to act | https://servat.unibe.ch/dfr/bge/c2117231.html |
| BGE 120 II 197 | 21.06.1994 | Apparent authority (Art. 33(3) CO); trade-usual scope | https://servat.unibe.ch/dfr/bge/c2120197.html |
| BGE 124 III 5 | 16.12.1997 | Presumption of capacity of judgement | https://servat.unibe.ch/dfr/bge/c3124005.html |
| BGE 130 III 591 | 13.08.2004 | Art. 101 CO: "any auxiliary person"; expert auxiliary | https://servat.unibe.ch/dfr/bge/c3130591.html |
| BGE 132 III 626 | 20.06.2006 | Actual consensus first (Art. 18 CO); mandatory attribution (CMR) | https://servat.unibe.ch/dfr/bge/c3132626.html |
| BGE 132 III 737 | 05.09.2006 | Fundamental error; time of assessment; good faith | https://servat.unibe.ch/dfr/bge/c3132737.html |
| BGE 134 II 235 | 02.04.2008 | Art. 16 CC applied to a minor's medical refusal | https://servat.unibe.ch/dfr/bge/c2134235.html |
| BGE 143 III 157 | 28.03.2017 | Representative's will decisive (Art. 32(1) CO) | https://servat.unibe.ch/dfr/bge/c3143157.html |
| BGE 144 III 93 | 22.01.2018 | Normative interpretation; principle of confidence | https://servat.unibe.ch/dfr/bge/c3144093.html |
| BGE 144 III 264 | 13.06.2018 | Capacity of judgement the normal case; burden; reversal | https://servat.unibe.ch/dfr/bge/c3144264.html |

### Other decisions

| Citation | Date | Topic | URL |
|---|---|---|---|
| Federal Administrative Court, B-2532/2024 (DABUS) | judgment 26.06.2025; press release 04.07.2025 | AI cannot be named inventor; human contributor can | https://www.bvger.ch/en/newsroom/media-releases/artificial-intelligence-is-not-an-inventor-2044 |

### Official and secondary sources

- Federal Council, "AI regulation: Federal Council to ratify Council of Europe Convention", media release, 12 February 2025. https://admin.ch/gov/en/start/documentation/media-releases.msg-id-104110.html
- Federal Office of Justice (Bundesamt für Justiz), "Künstliche Intelligenz" (dossier page), published 12 February 2025. https://www.bj.admin.ch/de/kuenstliche-intelligenz
- S. Drukarch, M. Winkler and S. Winkler (Pestalozzi), "Switzerland Sets Its Course On AI Legislation: Federal Council Outlines A Lean Regulatory Approach", 5 March 2025 (Legal 500 / Mondaq). https://www.legal500.com/intelligence/european-union/technology/switzerland-sets-its-course-on-ai-legislation-federal-council-outlines-a-lean-regulatory-approach
- Chambers and Partners, *Artificial Intelligence 2026 — Switzerland: Law and Practice*. https://chambers.com/practice-guides/guides/artificial-intelligence-2026/switzerland/law-and-practice

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code. This memorandum is academic research, not legal advice.*
