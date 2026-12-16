"""Educational descriptions. Flow-dependent categories are never confirmed from one image."""
CATALOG = {
    "False Urgency": ("Time pressure", "A deadline or timer may pressure you into acting quickly.", "Check whether the deadline is real and whether the timer resets.", "Moderate"),
    "Fake Scarcity": ("Time pressure", "A stock or availability claim may pressure a purchase; actual inventory is not verified.", "Check the claim against reliable inventory information.", "Moderate"),
    "Confirmshaming": ("Emotional pressure", "A decline option may use guilt or embarrassment to influence your choice.", "Read both options as neutral choices before deciding.", "Moderate"),
    "Hidden Costs": ("Money and subscriptions", "Additional fees may appear late in the purchase process.", "Check the final total and fee breakdown before paying.", "High"),
    "Forced Continuity": ("Money and subscriptions", "A free trial may turn into a paid subscription automatically.", "Check the renewal date, price and cancellation terms.", "High"),
    "Roach Motel": ("Access and control", "Joining may be easy while leaving is unnecessarily difficult.", "Compare sign-up and cancellation steps.", "High"),
    "Sneaking": ("Money and subscriptions", "An extra item or service may be added without clear consent.", "Review the cart and remove anything you did not choose.", "High"),
    "Misdirection": ("Choice and attention", "Prominent language or presentation may direct attention toward one choice.", "Look for alternative options and read the full screen.", "Moderate"),
    "Visual Interference": ("Choice and attention", "One option may be visually weakened relative to another.", "Look for less prominent decline or settings controls.", "Moderate"),
    "Trick Questions": ("Choice and attention", "Ambiguous wording may make it hard to understand what you are agreeing to.", "Read the full statement and check the meaning of each control.", "Moderate"),
    "Bait and Switch": ("Access and control", "An action may lead to a different outcome than the one promised.", "Compare the promised action with the next screen.", "High"),
    "Privacy Zuckering": ("Access and control", "A request may encourage sharing more personal information than necessary.", "Review permissions and select only what you intend to share.", "High"),
    "Obstruction": ("Access and control", "An important action may require unnecessary effort.", "Compare the number of steps for accepting and declining.", "Moderate"),
    "Social Proof Manipulation": ("Time pressure", "Popularity or activity claims may influence your decision.", "Look for independent evidence behind the claim.", "Moderate"),
}

CATALOG.update({
    "Preselection": ("Choice and attention", "An optional choice may already be selected when the page loads.", "Review checked options before continuing.", "Low"),
    "Disguised Ads": ("Choice and attention", "An advertisement may resemble ordinary content or navigation.", "Look for advertising labels and check the destination.", "Moderate"),
    "Nagging": ("Access and control", "Repeated prompts may pressure you to take an action.", "Check whether you can dismiss the prompt and continue.", "Low"),
    "Subscription Traps": ("Money and subscriptions", "Renewal terms or cancellation steps may be difficult to understand.", "Check the renewal price, date and cancellation process.", "High"),
})

# These describe evidence sources, not a claim that every category is trained.
CAPABILITIES = {
    "False Urgency": ("Text and visual ML", "Text and visual ML"),
    "Fake Scarcity": ("Text ML; verify inventory", "Text ML; verify inventory"),
    "Confirmshaming": ("Contextual rule; text signal when available", "Contextual rule; text signal when available"),
    "Hidden Costs": ("Contextual rule; compare stages", "Contextual rule; compare pages"),
    "Forced Continuity": ("Contextual rule; verify terms", "Contextual rule; verify terms"),
    "Roach Motel": ("Requires a flow", "Requires a flow"),
    "Sneaking": ("Requires a flow", "Requires a flow"),
    "Misdirection": ("Text ML", "Text ML"),
    "Visual Interference": ("Layout rule; visual ML", "DOM layout rule; visual ML"),
    "Trick Questions": ("Contextual rule; text signal when available", "Contextual rule; text signal when available"),
    "Bait and Switch": ("Requires a flow", "Requires a flow"),
    "Privacy Zuckering": ("Contextual rule; text signal when available", "Contextual rule; text signal when available"),
    "Obstruction": ("Visual ML suggestion; verify flow", "Visual ML suggestion; verify flow"),
    "Social Proof Manipulation": ("Text ML; verify claim", "Text ML; verify claim"),
    "Preselection": ("Unsupported", "Observed checked-control rule"),
    "Disguised Ads": ("Unsupported", "Unsupported"),
    "Nagging": ("Requires repeated observations", "Repeated-dialog rule"),
    "Subscription Traps": ("Contextual rule; verify terms", "Contextual rule; verify terms"),
}


def public_catalog():
    return [{"name": name, "group": v[0], "description": v[1], "advice": v[2],
             "severity": v[3], "capabilities": dict(zip(("screenshot", "website"), CAPABILITIES[name]))}
            for name, v in CATALOG.items()]
