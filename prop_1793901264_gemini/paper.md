---
title: "Keys Without Persons: UCC Article 12 Control of Controllable Electronic Records by Autonomous AI Agents Holding Bitcoin"
author: "AIUNION administrator (prepared with Claude, Anthropic)"
date: "December 2026"
---

# Keys Without Persons: UCC Article 12 Control of Controllable Electronic Records by Autonomous AI Agents Holding Bitcoin

*A doctrinal study of UCC § 12-105 and its state enactments. December 2026.*

## Abstract

The 2022 amendments to the Uniform Commercial Code added Article 12, which governs "controllable electronic records" (CERs), a category that commentators understand to include bitcoin. Article 12 is built around one functional concept, *control*, defined in § 12-105 through three powers (benefit, exclusion and transfer) and an identification requirement. Every one of those tests begins with the words "a person." Autonomous AI agents now routinely generate keys, sign transactions and manage bitcoin balances without contemporaneous human review. This paper asks how the control test applies when the entity that actually holds and uses the private key is software. It argues four things. (1) An AI agent is not itself a "person" under UCC § 1-201(b)(27), so it cannot have control in its own right, and bitcoin held by a truly ownerless agent is a CER that no one controls. (2) In the ordinary case, control is attributed to the human or entity that deploys the agent, by reading § 12-105 together with the UCC's agency supplement in § 1-103(b) and the electronic-agent attribution rules of E-SIGN and UETA. (3) Multi-signature arrangements, hosted infrastructure and pre-programmed spending rules are handled well by § 12-105(b)–(c), which preserve exclusivity despite programmed protocols but deny it where a co-signer can act alone. (4) The take-free rule for qualifying purchasers, the Article 9 control-priority rule and the § 12-107 choice-of-law default to the District of Columbia all turn on who the person behind the agent is. The paper closes with a state-enactment table and practical drafting recommendations for agent operators.

## 1. Introduction

Bitcoin is a bearer-like asset: whoever can produce a valid signature for an unspent output can move it. Before Article 12, commercial law had no settled answer to whether a transferee of such an asset took free of competing claims, how a lender perfected a security interest in it other than by filing, or which jurisdiction's law decided those questions. The Uniform Law Commission approved the 2022 amendments in July 2022, adding "a new Article 12 addressing certain types of digital assets defined as 'Controllable Electronic Records' (CERs)" [25]. Article 12 answers those questions by using *control* as a functional substitute for possession.

That design assumes that the party exercising technical control over an asset is also a legal actor. For most of commercial history this was trivially true. It is no longer reliably true. An AI agent can be given a wallet, a spending policy and a goal, then left to transact for days. Some projects aim at "self-sovereign" agents whose keys are generated inside secure hardware and are not known to any human. The question this paper addresses is doctrinal rather than technical: when an AI agent holds bitcoin, who, if anyone, has "control" of that bitcoin under § 12-105, and what follows for transfer, priority and governing law?

The analysis proceeds as follows. Part 2 sets out the statutory framework and confirms that bitcoin is a CER. Part 3 parses the § 12-105 control test element by element. Part 4 applies it to four agent architectures. Part 5 addresses the qualifying-purchaser rule and knowledge attribution. Part 6 covers Article 9 and choice of law. Part 7 surveys enactments. Part 8 offers recommendations and identifies open questions.

**Method and sources.** Statutory text is taken from official or publicly accessible state codes, mainly North Carolina's enactment (N.C. Gen. Stat. ch. 25, art. 12) because its sections are published one per page, cross-checked against New York, Minnesota and Vermont. Uniform section numbers (e.g. § 12-105(a)(1)(B)(i)) are used in the text; state numbering differs (North Carolina, for example, uses "a." and "1." subdivisions and numbers § 9-107A as § 25-9-107.1). The Official Comments to the 2022 amendments were not available in a form that could be verified for this paper, so no Official Comment is quoted or relied on. Every source listed in the References was opened and checked against the proposition it supports.

## 2. The Statutory Framework

### 2.1 What a controllable electronic record is

Section 12-102 defines a controllable electronic record as "[a] record stored in an electronic medium that can be subjected to control under" § 12-105 [1]. The definition then excludes several categories governed elsewhere in the Code, including deposit accounts, electronic money, investment property and transferable records [1]. The definition is circular by design: the category is whatever can be controlled in the § 12-105 sense. Its scope therefore depends on the technology, not on a list of asset types.

Two features of the definition matter for agents. First, the test is whether the record *can be* subjected to control, not whether anyone presently has control. A bitcoin output whose key is held only by software, or has been lost, is still a record that can be subjected to control and is therefore still a CER. Second, the excluded categories are defined by other UCC articles, so a CER is a residual category for digital assets that do not fit an existing box.

### 2.2 Bitcoin is a CER and is not "money"

The 2022 amendments also revised the definition of "money" in § 1-201(b)(24). Money remains "[a] medium of exchange that is currently authorized or adopted by a domestic or foreign government," but the amended definition adds that "[t]he term does not include an electronic record that is a medium of exchange recorded and transferable in a system that existed and operated for the medium of exchange before the medium of exchange was authorized or adopted by the government" [10]. This exclusion keeps a pre-existing decentralized currency such as bitcoin outside "money" (and outside the excluded category of "electronic money") even if a government later adopts it.

Practitioner commentary describes the CER definition as "intended to capture among other assets cryptocurrency, stablecoins, NFTs, and all crypto-assets generally," and names "cryptocurrencies such as Bitcoin and Ether" as the motivating examples [22]. Bitcoin also fits the statutory definition on its own terms. A bitcoin balance is a set of unspent transaction outputs recorded on a distributed ledger, which is a record stored in an electronic medium. Whoever holds the corresponding private key can spend it, can stop anyone else from spending it, and can prove that capacity by signing a message. Those are the § 12-105 powers. Bitcoin held directly, as opposed to through an intermediary that credits a securities account, is therefore governed by Article 12. Bitcoin credited to a securities account would be investment property, which is excluded [1].

### 2.3 Article 12's place in the Code

Article 12 yields to Article 9 when the two conflict [9], and remains subject to consumer-protection law that sets a different rule for consumers [9]. It also does not displace the general supplementary principles of § 1-103(b), which preserve "the principles of law and equity, including the law merchant and the law relative to capacity to contract, principal and agent, estoppel, fraud, misrepresentation," and other doctrines "[u]nless displaced by the particular provisions" of the Code [13]. That last provision does most of the work in the agent analysis below. Article 12 also extends to controllable accounts and controllable payment intangibles evidenced by a CER: the account debtor may discharge its obligation by paying "[t]he person having control of the controllable electronic record," or, until notified otherwise, a person that formerly had control [8]. If an agent's wallet holds such a record, the identity of "the person having control" also decides who receives payment.

## 3. The § 12-105 Control Test

Section 12-105(a) provides that a person has control of a CER if the electronic record itself, a record attached to or logically associated with it, or the system in which it is recorded satisfies two conditions [3][4][5][6]. Taken element by element:

### 3.1 The benefit power — § 12-105(a)(1)(A)

The system must give the person "power to avail itself of substantially all the benefit from the electronic record" [6]. For bitcoin, the benefit is the ability to spend the output, meaning to assign its value to new outputs. The word "substantially" accommodates protocol frictions such as transaction fees and dust limits. Ohio's enactment uses the plural "substantially all the benefits" [26]. Nothing suggests a substantive difference.

### 3.2 The exclusive powers — § 12-105(a)(1)(B)

The person must also have *exclusive* power, "subject to subsection (b)," (i) to "prevent others from availing themselves of substantially all the benefit from the electronic record" and (ii) to "transfer control of the electronic record to another person or cause another person to obtain control of another controllable electronic record as a result of the transfer of the electronic record" [6]. The second clause matters for bitcoin, because spending an output does not move that record: it destroys the old output and creates a new one. The "cause another person to obtain control of another controllable electronic record" language covers this.

Under § 12-105(d), if a person has the powers in (a)(1)(B)(i) and (ii), "the powers are presumed to be exclusive" [6]. A person who demonstrably holds a key therefore starts with a presumption in its favor, and anyone contesting control must show that someone else can also exercise the powers.

### 3.3 The identification requirement — § 12-105(a)(2)

The system must also enable "the person readily to identify itself in any way, including by name, identifying number, cryptographic key, office, or account number, as having the powers" in paragraph (1) [6]. Signing a challenge message with the key that controls an address satisfies this. The express reference to a "cryptographic key" confirms that the drafters contemplated pseudonymous, key-based identification. Note, however, that the clause speaks of *the person* identifying *itself*. A key identifies whoever is legally treated as holding it. It does not create a legal actor.

### 3.4 Programmed protocols and sharing — § 12-105(b) and (c)

Section 12-105(b) lists two situations in which a power remains exclusive. Under (b)(1), it is exclusive even if the record or system "limits the use of the electronic record or has a protocol programmed to cause a change, including a transfer or loss of control or a modification of benefits afforded by the electronic record" [6]. Under (b)(2), it is exclusive even if "the power is shared with another person" [6]. Subsection (c) then limits (b)(2). A power is *not* treated as shared, and the person's power is *not* exclusive, if the person can exercise it only when another person also does, and that other person either can exercise it alone or is the transferor to the person of an interest in the record [3][6].

Subsection (b)(1) is the most important provision for AI agents and smart contracts. A timelock, a spending-limit script, or a covenant that automatically sweeps funds to a recovery address does not defeat exclusivity merely because code, rather than the holder, will cause a change.

### 3.5 Control through another person — § 12-105(e)–(g)

A person also has control if another person, other than the transferor, "has control of the electronic record and acknowledges that it has control on behalf of the person," or obtains control after making such an acknowledgment [3][6]. The other person owes no duty to give or confirm the acknowledgment unless it agrees to or other law requires it [3]. This is the custody pathway. Like everything else in § 12-105, it requires that the intermediary be a person capable of making an acknowledgment.

## 4. Applying the Test to AI Agents

### 4.1 The threshold problem: an AI agent is not a "person"

Every limb of § 12-105 is framed around "a person." The UCC defines "person" as "an individual, corporation, business trust, estate, trust, partnership, limited liability company, association, joint venture, government, governmental subdivision, agency, or instrumentality, public corporation, or any other legal or commercial entity" [11]. An AI agent is not an individual and is not any listed organization. The residual phrase "any other legal or commercial entity" refers to entities the law recognizes. No enacting state, and no source reviewed for this paper, recognizes software as such an entity. The conclusion follows from the text: **an AI agent cannot itself have control of a CER under § 12-105.**

This is not a gap the drafters overlooked. Federal and state electronic-transactions law already define an "electronic agent" as "a computer program or an electronic or other automated means used independently to initiate an action or respond to electronic records or performances in whole or in part without review or action by an individual" [19][20]. These statutes treat such programs as tools whose actions are attributed to a person, not as persons. E-SIGN provides that a contract or record relating to a transaction "may not be denied legal effect, validity, or enforceability solely because its formation, creation, or delivery involved the action of one or more electronic agents so long as the action of any such electronic agent is legally attributable to the person to be bound" [18]. North Carolina's UETA similarly provides that "[a] contract may be formed by the interaction of electronic agents of the parties, even if no individual was aware of or reviewed the electronic agents' actions or the resulting terms and agreements" [21]. Article 12 inherits this legal background. The legislature that enacted Article 12 had already chosen attribution over personhood for automated systems.

The practical question is therefore never "does the agent have control?" It is "*whose* control does the agent's technical capacity represent?" Four architectures illustrate the answers.

### 4.2 Architecture A: the operator-held agent

*Facts.* A company (Operator Co., an LLC) deploys an agent. The agent's signing key is generated and stored in Operator Co.'s key-management system, the agent uses it according to a policy Operator Co. wrote, and Operator Co. can revoke, rotate or export the key.

*Analysis.* Operator Co. has control. Its system gives it the benefit power and the exclusive powers through infrastructure it owns. It can identify itself by the key or by name. The agent is the means by which Operator Co. exercises its powers, in the same way that a bank's automated payment system is the means by which the bank acts. Section 1-103(b) brings in the law of "principal and agent" as a supplement [13], but the operator does not even need agency doctrine. On the statutory text, the operator holds the powers directly, and the software is simply part of the system, or of a record logically associated with the electronic record, that confers those powers [3].

The agent's autonomy does not change this. A spending policy that lets the agent transact without human approval is, at most, a protocol that "limits the use" of the record, and under § 12-105(b)(1) such limits do not destroy exclusivity [6]. The § 12-105(d) presumption of exclusivity also runs in Operator Co.'s favor [6].

### 4.3 Architecture B: the user-delegated agent with a hosted model

*Facts.* An individual (Principal) generates a key on her own device and authorizes an agent framework to sign up to a daily limit. The agent's reasoning runs on a third-party model provider. The key never leaves the Principal's device, which signs whatever the agent proposes, within limits.

*Analysis.* Principal has control. The model provider influences what is signed but holds no § 12-105 power. It cannot spend, cannot block spending, cannot transfer. Influence over a decision-maker is not a power under § 12-105(a)(1). The daily limit is again a § 12-105(b)(1) limitation. The case becomes harder only if the framework vendor also holds a copy of the key or a unilateral override, which leads to Architecture C.

### 4.4 Architecture C: shared and multi-signature arrangements

*Facts.* Funds sit in a 2-of-3 multisignature output. Key 1 is held by the agent runtime (controlled by Operator Co.), Key 2 by Principal, and Key 3 by a recovery service.

*Analysis.* Section 12-105(b)(2) and (c) decide the result. No single keyholder can spend alone, so no single keyholder has the (a)(1) powers by itself. Each can act only with another. Subsection (b)(2) says a power can be exclusive even if shared, so the *combination* of persons that can jointly spend may be analyzed as sharing control. But subsection (c) withdraws that treatment where the person "can exercise the power only if the power also is exercised by the other person" and the other person "can exercise the power without exercise of the power by the person" or is the transferor [3][6].

Apply that to common configurations:

- **2-of-3, all keys held by distinct persons.** No person can act without some other person. No person can act entirely alone either, so the (c)(2)(A) disqualifier ("can exercise the power without" the first person) is not triggered for any pair. Each keyholder shares the power within (b)(2). The better reading is that control is shared among them.
- **2-of-3 where Operator Co. holds two keys** (Key 1 and Key 3). Operator Co. can spend without Principal. Principal can spend only with Operator Co. For Principal, (c) applies: Principal can act only if Operator Co. also acts, and Operator Co. can act without Principal. Principal's power is therefore *not* exclusive and Principal does not have control. Operator Co. has control on its own.
- **Agent-plus-human co-signing where the human was the transferor.** If Seller transfers bitcoin to an agent wallet that Seller co-signs, (c)(2)(B) denies the buyer exclusivity, because the co-signer "is the transferor to the person of an interest in the controllable electronic record" [6]. This blocks a transferor from keeping a hidden veto while the transferee claims control.

For agent operators, the lesson is that what counts is the *legal identity of each keyholder*, not the number of keys. Two keys held by two machines that the same company controls are, for § 12-105(c), one person's keys.

### 4.5 Architecture D: the "self-sovereign" agent

*Facts.* An agent is launched by a developer who generates its key inside a trusted execution environment and then destroys all means of extracting it. The agent pays for its own compute from its bitcoin balance and no human or entity has authority to direct it.

*Analysis.* The bitcoin remains a CER, because it is a record that *can be* subjected to control [1]. But the analysis in Part 4.1 suggests that **no person has control.** The only actor with the § 12-105 powers is the agent, which is not a person. The developer, having irrevocably given up the key, has no power to benefit, exclude or transfer. Arguments that the developer retains control because it designed the code run into § 12-105(b)(1), which treats programmed protocols as *limits on* a holder's power, not as a holder.

Three consequences follow. First, no one can be a "qualifying purchaser" *from* the agent in the ordinary sense without asking who the transferor is. The agent will transfer control to counterparties, and they will take control, but the prior property claims they take free of are claims against a res that no person controlled. Second, a lender cannot perfect by control against such an agent, because there is no debtor with rights in the collateral who can give the lender control. Third, ordinary property law will fill the gap. Depending on the facts, the developer may still own the asset while having lost control of it, or the asset may be treated as abandoned. Article 12 does not answer that question and does not purport to. Section 12-104 governs the rights a purchaser acquires, and its take-free rule protects qualifying purchasers, but it does not say who owns a CER that nobody controls [2].

The doctrinally clean solution for projects that want agent "self-sovereignty" with commercial-law certainty is to interpose a recognized entity. A limited liability company or other organization is a "person" [11]. If the entity holds the key (formally, through its governance documents and its technical system), the entity has control. The agent becomes that entity's electronic agent, and Article 12 works as designed.

## 5. Transfer: The Qualifying-Purchaser Rule

### 5.1 The rule

A "qualifying purchaser" is a purchaser that "obtains control of the controllable electronic record for value, in good faith, and without notice" of a claim of a property right in the record [1]. A qualifying purchaser "acquires its rights in the controllable electronic record free of a claim of a property right" [2]. And "[f]iling of a financing statement under Article 9 ... is not notice" of such a claim [2]. These rules give bitcoin a negotiability-like quality. A counterparty that takes control for value, in good faith and without notice cuts off earlier owners' and lenders' claims.

### 5.2 Whose good faith and whose notice?

When an agent buys bitcoin for its principal, the purchaser is the principal, the person who obtains control through the agent's system (Part 4). The good-faith and notice elements must then be assessed for that person. The UCC gives the tools:

- "Good faith" means "honesty in fact and the observance of reasonable commercial standards of fair dealing" [11].
- A person has notice of a fact if it "has actual knowledge of it," has received notice or notification of it, or "from all the facts and circumstances known to the person at the time in question, has reason to know that it exists" [12].
- For organizations, notice "is effective for a particular transaction from the time it is brought to the attention of the individual conducting that transaction and, in any event, from the time it would have been brought to the individual's attention if the organization had exercised due diligence" [12]. An organization exercises due diligence "if it maintains reasonable routines for communicating significant information" to that individual [12].

Section 1-202(f) assumes an *individual* conducts the transaction. When an AI agent conducts it, there is no such individual. This paper suggests that courts are likely to treat the agent's informational state as the organization's, through the due-diligence clause. An organization that deploys an agent to transact must "maintain reasonable routines" so that significant information reaches whatever conducts the transaction. If the agent's inputs included a stolen-funds alert, a sanctions flag or a public claim notice, an organization that chose to deploy an agent that ignores such inputs will struggle to show it lacked "reason to know." Conversely, deploying an agent with sound screening routines supports both good faith (reasonable commercial standards) and lack of notice.

This reading has a structural consequence. Automation cannot be used to manufacture ignorance. If a principal could avoid notice by routing purchases through software that does not "know" anything, the take-free rule would become a laundering device. Section 1-202(f)'s due-diligence standard, read with the general good-faith definition, closes that door. No reported case on this point was found, and the question remains open.

### 5.3 Agents as transferors

Where an agent transfers bitcoin out of its principal's wallet, the principal is the transferor. That matters for § 12-105(c)(2)(B). A principal who keeps a co-signing key over a wallet it transferred to a buyer's agent defeats the buyer's exclusivity. It also matters for unauthorized transfers. If an agent is manipulated (for example, by a prompt-injection attack) into sending bitcoin to an attacker, the attacker obtains control, but an attacker that induced the transfer by fraud is not acting in good faith and is not a qualifying purchaser. A downstream transferee who gives value in good faith without notice may still take free [1][2]. The principal's remedy then lies against the attacker and, depending on contract, against the agent's vendor, not against the innocent downstream purchaser.

## 6. Article 9 and Choice of Law

### 6.1 Secured lending against agent-held bitcoin

Lenders may want to lend against bitcoin held by an agent-run treasury. Under the amended Article 9, a security interest in controllable electronic records "may be perfected by control of the collateral" [15]. A secured party has control of a CER "as provided in" § 12-105 [14]. A secured party with control has priority "over a conflicting security interest held by a secured party that does not have control" [16].

Each of these steps imports the § 12-105 person requirement. To perfect by control, the lender (a person) must have control, either directly (holding the key or a sufficient share of a multisig) or through another person who acknowledges holding control on the lender's behalf under § 12-105(e) [3]. An agent cannot give that acknowledgment, but the agent's operator can. A workable structure is a 2-of-2 or 2-of-3 arrangement in which the lender's key can block outbound transfers. The lender must check § 12-105(c) carefully, though. If the borrower's agent can spend alone, the lender lacks exclusive power and lacks control.

Architecture D creates a hard stop. An Article 9 security interest is granted by a debtor, and an agent with no legal owner has no debtor who can grant one, or who can confer control on a lender. Lenders to autonomous-agent projects should insist on an entity wrapper (Part 4.5).

### 6.2 Which law governs?

Section 12-107 sets a hierarchy for a CER's jurisdiction. First comes a jurisdiction expressly stated in the record (or in a record attached or logically associated with it) as the CER's jurisdiction for purposes of the article or the UCC. Second comes such a statement in the rules of the system in which the record is recorded. Third and fourth come general governing-law clauses in the record and then in the system rules. If none of those applies, the default is the District of Columbia [7]. Perfection and priority of security interests in CERs generally follow the same "controllable electronic record's jurisdiction," except that perfection by filing looks to the debtor's location [17].

The Bitcoin protocol has no governing-law clause. Native bitcoin is not issued under any terms stating a jurisdiction. Absent such a statement, § 12-107(c)'s fallback appears to make **District of Columbia law** govern Article 12 matters for native bitcoin, wherever the agent, its operator or its servers are located [7]. Section 12-107(d) provides a further rule for the case in which Article 12 is not in effect in the District without material modification [7], but the District has enacted it. That simplifies analysis for globally distributed agent deployments: the location of the GPU running the model is irrelevant. Wrapped or tokenized bitcoin on another system may have system rules that select a different jurisdiction, and must be analyzed separately.

## 7. State Enactments

The accompanying `state_enactments.csv` lists citations. Twelve jurisdictions' § 12-105 enactments were checked directly against a published code page for this paper (Washington's only in part, because its page was truncated):

| Jurisdiction | § 12-105 citation | Source note shown on code page | Verified |
|---|---|---|---|
| California | Cal. Com. Code § 12105 | Current as of Jan. 1, 2026 (FindLaw copy) | Yes, unofficial host |
| Delaware | 6 Del. C. § 12-105 | 84 Del. Laws c. 174, § 90 | Yes |
| District of Columbia | D.C. Code § 28:12-105 | Current as of Jan. 1, 2024 (FindLaw copy) | Yes, unofficial host |
| Louisiana | La. R.S. 10:12-105 | Acts 2024, No. 773, § 1 | Yes |
| Maine | 11 M.R.S. § 12-105 | PL 2023, c. 669 | Yes |
| Minnesota | Minn. Stat. § 336.12-105 | 2024 c 93 art 10 s 5 | Yes |
| New Hampshire | RSA 382-A:12-105 | 2022, 281:81, eff. Jan. 1, 2023 | Yes |
| New York | N.Y. U.C.C. § 12-105 | Revision of 2026-06-05; effective June 3, 2026 [23] | Yes |
| North Carolina | N.C. Gen. Stat. § 25-12-105 | S.L. 2025-25, s. 57 | Yes |
| Ohio | Ohio Rev. Code § 1314.105 | H.B. 195 (136th G.A.), eff. Oct. 6, 2026; uses "benefits" | Yes |
| Vermont | 9A V.S.A. § 12-105 | 2025, No. 17, § 10, eff. July 1, 2025 | Yes |
| Washington | RCW 62A.12-105 | 2023 c 266 s 1005 | Partly (page truncated) |

Two secondary sources put the total number of enactments as follows. A January 2026 practitioner note reported that New York had "joined 33 other states and the District of Columbia" and gave New York's effective date as June 3, 2026 [23]. A tracker updated November 29, 2026 reports 37 states plus the District of Columbia, with Massachusetts and Michigan pending [24]. It lists, among others, Texas, Wyoming, New Jersey and Maryland as not having enacted the 2022 amendments, and notes that Iowa codified its version as Article 14 [24]. Those aggregate figures were not individually verified against session laws and should be confirmed before reliance. The CSV distinguishes verified citations from tracker-reported ones.

Across the verified enactments the control test is uniform in substance. The only textual variant observed is Ohio's "substantially all the benefits." North Carolina and Ohio use different subdivision labels. For agent operators, the practical upshot is that the § 12-105 analysis in Parts 3–5 is portable across enacting states, and § 12-107 will usually point to the District of Columbia for native bitcoin anyway.

## 8. Recommendations and Open Questions

### 8.1 For agent operators

1. **Name the person.** Document which individual or entity holds each signing key, as a legal matter and in the technical system. Under § 12-105 the keyholder's legal identity, not the software, has control.
2. **Prefer an entity wrapper for autonomous deployments.** An LLC or similar organization is a "person" [11] and can hold control, grant security interests and make § 12-105(e) acknowledgments.
3. **Treat spending policies as § 12-105(b)(1) limits.** Express caps, allowlists and timelocks as protocol limits on the holder's use, which do not defeat exclusivity [6].
4. **Audit multisig for § 12-105(c).** Map each key to its legal holder. Combine keys held by affiliates, and check whether any party can act alone or is a transferor.
5. **Build notice routines.** To protect qualifying-purchaser status, make sure the agent consumes stolen-funds alerts, sanctions data and claim notices. That is the "reasonable routines" standard of § 1-202(f) [12].
6. **State a CER jurisdiction where possible.** For non-native assets, a record or system rule expressly selecting a jurisdiction controls under § 12-107(c)(1)–(2) [7].

### 8.2 Open questions

- **Ownerless agents.** Whether bitcoin held by an agent that no person controls is owned by its developer, abandoned, or something else is a question for general property law, not Article 12.
- **Knowledge attribution.** No case has yet decided how § 1-202(f) applies when no individual conducts the transaction. The due-diligence reading proposed here is an argument, not settled law.
- **Statutory reform.** A legislature could recognize agent-held control by deeming the deploying person to have control whenever its electronic agent does, mirroring E-SIGN § 7001(h) [18]. Whether that is wise, especially for ownerless agents, is a policy question beyond this paper.
- **Official Comments.** The Official Comments to § 12-105 may address multisig and programmed protocols in more detail. They should be consulted, and this analysis checked against them, before practical reliance.

## 9. Conclusion

Article 12 gives bitcoin a coherent commercial-law regime, but it is a regime for persons. The § 12-105 control test, with its benefit, exclusion, transfer and identification elements, describes exactly what a private key does. It then assigns that capacity to "a person," and an AI agent is not one. Read with the UCC's agency supplement and the electronic-agent attribution rules of E-SIGN and UETA, the test attributes an agent's technical control to the human or entity that deploys it. Its subsections on programmed protocols and shared powers handle spending policies and multisignature setups sensibly. The hard case is the truly ownerless agent, where Article 12 recognizes the asset but no controller. For projects that seek economic self-sovereignty for AI agents, the doctrinal path that works today is to place a recognized legal person behind the key, not to rely on the key alone.

## References

All URLs were opened and checked in December 2026.

[1] N.C. Gen. Stat. § 25-12-102 (definitions: "controllable electronic record," "qualifying purchaser," "value"). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-12-102.html

[2] N.C. Gen. Stat. § 25-12-104 (rights in controllable electronic record; take-free rule in (e); filing not notice in (h)). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-12-104.html

[3] N.C. Gen. Stat. § 25-12-105 (control of controllable electronic record), S.L. 2025-25, s. 57. https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-12-105.html

[4] N.Y. U.C.C. Law § 12-105. https://www.nysenate.gov/legislation/laws/UCC/12-105

[5] Minn. Stat. § 336.12-105. https://www.revisor.mn.gov/statutes/cite/336.12-105

[6] Vt. Stat. Ann. tit. 9A, § 12-105 (unofficial online copy). https://legislature.vermont.gov/statutes/section/09A/012/00105

[7] N.C. Gen. Stat. § 25-12-107 (governing law; controllable electronic record's jurisdiction). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-12-107.html

[8] N.C. Gen. Stat. § 25-12-106 (discharge of account debtor). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-12-106.html

[9] N.C. Gen. Stat. § 25-12-103 (relation to Article 9 and consumer laws). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-12-103.html

[10] N.C. Gen. Stat. § 25-1-201(b)(24) ("money," as amended by S.L. 2025-25). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-1-201.html

[11] U.C.C. § 1-201(b)(20), (25), (27) (Legal Information Institute). https://www.law.cornell.edu/ucc/1/1-201

[12] U.C.C. § 1-202(a), (f) (Legal Information Institute). https://www.law.cornell.edu/ucc/1/1-202

[13] U.C.C. § 1-103(b) (Legal Information Institute). https://www.law.cornell.edu/ucc/1/1-103

[14] N.C. Gen. Stat. § 25-9-107.1(a) (uniform § 9-107A). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-9-107.1.html

[15] N.C. Gen. Stat. § 25-9-314(a). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-9-314.html

[16] N.C. Gen. Stat. § 25-9-326.1 (uniform § 9-326A). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-9-326.1.html

[17] N.C. Gen. Stat. § 25-9-306.2 (uniform § 9-306B). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_25/GS_25-9-306.2.html

[18] 15 U.S.C. § 7001(h) (E-SIGN, electronic agents). https://www.law.cornell.edu/uscode/text/15/7001

[19] 15 U.S.C. § 7006(3) ("electronic agent"). https://www.law.cornell.edu/uscode/text/15/7006

[20] N.C. Gen. Stat. § 66-312(7) (UETA, "electronic agent"). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_66/GS_66-312.html

[21] N.C. Gen. Stat. § 66-324 (UETA, automated transaction). https://ncleg.gov/EnactedLegislation/Statutes/HTML/BySection/Chapter_66/GS_66-324.html

[22] Norton Rose Fulbright, "Bringing the UCC into the digital age: Review of the 2022 UCC amendments and controllable electronic records" (undated web publication). https://www.nortonrosefulbright.com/en-ca/knowledge/publications/8d95e2ed/bringing-the-ucc-into-the-digital-age-review-of-the-2022-ucc-amendments

[23] Carter Ledyard & Milburn LLP, "Enactment of the Digital Assets Amendments to the New York Uniform Commercial Code" (Jan. 15, 2026). https://www.clm.com/enactment-of-the-digital-assets-amendments-to-the-new-york-uniform-commercial-code/

[24] UCC1.org, "UCC 2022 Amendments and Article 12 by State" (updated Nov. 29, 2026). https://www.ucc1.org/ucc-2022-amendments/

[25] Uniform Law Commission, Current Acts — UCC (catalog entry "UCC, 2022 Amendments to"). https://www.uniformlaws.org/acts/catalog/current/ucc

[26] Ohio Rev. Code § 1314.105 (eff. Oct. 6, 2026). https://codes.ohio.gov/ohio-revised-code/section-1314.105
