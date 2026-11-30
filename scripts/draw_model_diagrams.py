"""Render the annotated process diagrams for the standard rental-market model."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.font_manager import FontProperties
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch


OUT = Path(__file__).resolve().parents[1] / "docs" / "diagrams"
WIDTH, HEIGHT = 14.4, 9.0
INK, MUTED, LINE = "#172F3D", "#435A65", "#466878"
BLUE = ("#EFF5FA", "#407298")
GREEN = ("#EAF5F0", "#267462")
GOLD = ("#FCF4E5", "#966019")
GREY = ("#F3F5F5", "#697D85")
PURPLE = ("#F3F0F8", "#76608A")


def sheet(title, subtitle, number, source):
    fig = plt.figure(figsize=(WIDTH, HEIGHT), facecolor="white")
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, WIDTH), ylim=(HEIGHT, 0))
    ax.set_axis_off()
    ax.text(.58, .38, title, va="top", size=26, weight="bold", color=INK)
    ax.text(.61, 1.03, subtitle, va="top", size=13, color=MUTED)
    ax.plot([.6, 13.8], [8.48, 8.48], color="#CAD5D8", lw=.8)
    ax.text(.6, 8.65, source, va="top", size=9.2, color=MUTED)
    ax.text(13.8, 8.65, f"{number} / 4", va="top", ha="right", size=9.2, color=MUTED)
    return fig, ax


def wrap(ax, text, width, size, weight):
    """Wrap at the printed width so the PDF and PNG use the same lines."""
    font = FontProperties(size=size, weight=weight)
    renderer = ax.figure.canvas.get_renderer()
    lines = []
    for paragraph in text.splitlines():
        line = ""
        for word in paragraph.split():
            proposed = f"{line} {word}".strip()
            pixels = renderer.get_text_width_height_descent(proposed, font, ismath=False)[0]
            if line and pixels > width * ax.figure.dpi:
                lines.append(line)
                line = word
            else:
                line = proposed
        lines.append(line)
    return lines


def card(ax, x, y, w, h, title, body, palette=BLUE, *, size=12, heading=14):
    fill, accent = palette
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=.09",
                                facecolor=fill, edgecolor=accent, linewidth=1, zorder=2))
    top = y + .13
    for content, pts, weight, color in ((title, heading, "bold", accent), (body, size, "normal", INK)):
        for line in wrap(ax, content, w - .37, pts, weight):
            ax.text(x + .18, top, line, va="top", size=pts, weight=weight, color=color,
                    parse_math=False, zorder=3)
            top += pts * 1.28 / 72
        top += .04
    if top - .09 > y + h:
        raise ValueError(f"Text exceeds the card height: {title}")


def arrow(ax, points):
    """Draw a directed orthogonal path, keeping arrowheads out of the boxes."""
    if len(points) > 2:
        xs, ys = zip(*points[:-1])
        ax.plot(xs, ys, color=LINE, lw=1.25, solid_joinstyle="round", zorder=1)
    ax.add_patch(FancyArrowPatch(points[-2], points[-1], arrowstyle="-|>", mutation_scale=13,
                                 color=LINE, lw=1.25, shrinkA=0, shrinkB=1, zorder=1))


def section(ax, x, y, text):
    ax.text(x, y, text, va="top", size=12, weight="bold", color=INK)


def monthly_clock():
    fig, ax = sheet("How the rental market advances one month",
                    "The standard four-policy comparison starts each policy from the same matched city within a seed.",
                    1, "Code: Simulation.__init__, _select_initial_city_residents and step  •  scripts/run_experiments.py")
    left, w = .6, 4.24
    section(ax, left, 1.59, "Month 0   /   Build and match the city")
    opening = [
        (1.96, 1.36, "Assign units and households",
         "Nine neighborhoods start with 100 rentals each. Each of 90 owners gets ten opening rentals. Draw household traits, workplaces and search information."),
        (3.68, 1.42, "Find 540 willing residents",
         "Opening asks are five times fixed maintenance. Applicants compare visible homes with the suburbs. Draw replacements and recheck matches until 540 choose the city."),
        (5.48, 1.48, "Save the opening city",
         "First lease terms are uniform from 1 to 12 months. Add 900 dormant reserve units. Copy the matched city and assign each policy’s regulated share."),
    ]
    for y, h, title, body in opening:
        card(ax, left, y, w, h, title, body, GREY, size=11.6)
    for start, stop in [(3.32, 3.68), (5.10, 5.48)]:
        arrow(ax, [(2.72, start), (2.72, stop)])
    card(ax, left, 7.19, w, 1.13, "How occupancy feeds back into rent",
         "Suburban rent is 1.00× the city rent index at 70% occupancy and 0.70× at 95%. Occupancy uses all admitted rentals.", GREEN, size=11.3, heading=12.6)
    x, right = 5.57, 7.68
    section(ax, x, 1.59, "Months 1–360   /   Repeat in execution order")
    steps = [
        ("1   Freeze owner evidence and update the month",
         "Process expiring income streams and demographic exits. Apply wear, finish renovations, review upkeep, and draw potential immigrants."),
        ("2   Update households and neighborhoods",
         "Apply income changes and execute any pending moves. Refresh neighborhood income, group composition and the occupied-rent reference."),
        ("3   Owners decide which homes to offer",
         "Withdraw eligible vacancies, start funded renovations, assess re-entry and reserve admission, then price vacancies and offer expiring tenants a renewal."),
        ("4   Set suburban rent and run the shared search",
         "Use pre-search city occupancy to price the suburbs. Issue eligible buyout offers. Shuffle the seekers and resolve each household’s choice in turn."),
        ("5   Settle and record the month",
         "Archive departures, refresh neighborhoods, collect rent and pay on-market upkeep. Check consistency and save events, accounts and monthly histories."),
    ]
    for i, (title, body) in enumerate(steps):
        y = 1.96 + i * 1.27
        card(ax, x, y, right, 1.04, title, body, [BLUE, BLUE, GOLD, GREEN, PURPLE][i], size=11.7)
        if i < len(steps) - 1:
            arrow(ax, [(9.4, y + 1.04), (9.4, y + 1.27)])
    arrow(ax, [(left+w, 6.20), (5.17, 6.20), (5.17, 2.48), (x, 2.48)])
    arrow(ax, [(x+right, 7.56), (13.79, 7.56), (13.79, 2.48), (x+right, 2.48)])
    ax.text(14, 5.05, "next month", rotation=90, ha="center", va="center", size=11, color=MUTED)
    return fig


def owner_decisions():
    fig, ax = sheet("How landlords value a unit",
                    "The same local forecast supports four decisions. The alternative use of the unit and the time horizon change with the decision.",
                    2, "Code: MarketMonth.from_city  •  LandlordAppraisal  •  RentForecast  •  Simulation._withdraw_long_vacancies and _reactivate_withdrawn")
    card(ax, .60, 1.70, 4.30, 1.63, "What the owner can observe",
         "Sample same-neighborhood signed rents and renewals from the previous 24 months, plus current vacancies, their last posted asks and time listed. The owner’s information score controls the fraction seen.", BLUE, size=11.5)
    card(ax, 5.20, 1.70, 4.00, 1.63, "Estimate discounted net income",
         "For each feasible ask, forecast the chance and timing of leasing, signed rent and later occupancy. Discount expected rent receipts less operating costs. Vacancy delays receipts.", GOLD, size=11.5)
    card(ax, 9.50, 1.70, 4.30, 1.63, "Which prices are feasible?",
         "Apply the legal limits and upkeep floor. The quote ceiling uses 120% of mean occupied rent within ±1 quality point locally, with a quality-adjusted fallback if the band is empty.", BLUE, size=11.5)
    arrow(ax, [(4.90, 2.49), (5.20, 2.49)])
    arrow(ax, [(9.50, 2.49), (9.20, 2.49)])
    xs, width = [.60, 3.95, 7.30, 10.65], 3.15
    centers = [x + width / 2 for x in xs]
    ax.plot([7.20, 7.20], [3.33, 3.58], color=LINE, lw=1.25)
    ax.plot([centers[0], centers[-1]], [3.58, 3.58], color=LINE, lw=1.25)
    decisions = [
        ("List or renew", "12 months + expected vacancy\nChoose the feasible quote with the greatest expected net income. At renewal, weigh acceptance against rejection and reletting. An above-cap incumbent can keep the current rent."),
        ("Renovate", "120 months\nCompare upgrading with continuing at current quality. Gains of 1, 2 or 3 points cost 4, 10 or 20 times last rent and take 2, 4 or 6 months. Include lost rent and higher upkeep. Use cash on hand."),
        ("Admit a reserve unit", "240 months\nCompare renting with the unit’s alternative use. With observed local evidence and a positive discounted gain, admit the unit to rental stock and apply ordinary listing rules."),
        ("Offer a buyout", "240 months\nCompare releasing the unit with the no-deal path. Limit the gain by available cash, deduct the $500 turnover fee, and offer only a positive amount at an eligible expiry."),
    ]
    for x, center, (title, body) in zip(xs, centers, decisions):
        arrow(ax, [(center, 3.58), (center, 3.85)])
        card(ax, x, 3.85, width, 2.32, title, body, GOLD, size=11.4)
    section(ax, .61, 6.47, "What happens to an unlet unit?")
    card(ax, .60, 6.83, 6.44, 1.29, "Continue listing or withhold the quote",
         "Hold the opening ask for its forecast wait, then mark down 2% monthly within bounds. If floor and ceiling conflict, withhold the offer and keep counting vacancy.", GREY, size=11.6)
    card(ax, 7.36, 6.83, 6.44, 1.29, "Withdraw or return",
         "At 24 completed vacant rental months, an unregulated unit withdraws. Upkeep stops. Return requires local evidence and a positive gain above the lowest forecast recorded since withdrawal.", GREY, size=11.6)
    arrow(ax, [(7.04, 7.46), (7.36, 7.46)])
    return fig


def household_choices():
    fig, ax = sheet("How a household chooses where to live",
                    "The household compares discounted utility on its turn. A listing taken by an earlier household disappears from the next household’s choices.",
                    3, "Code: Simulation._buyouts and _ordinary_choices  •  FrozenForecast  •  minimum_ask  •  Transactions.complete_expiry_buyout")
    card(ax, .60, 1.68, 6.30, 1.02, "Join one shuffled queue",
         "Pool applicants, expiring tenants, buyout recipients, displaced households and residents unable to pay. New applicants accrue at 540 × annual immigration rate / 12 per month.", BLUE, size=11.7)
    card(ax, 7.50, 1.68, 6.30, 1.02, "Sample available listings",
         "Draw the tenant’s information fraction of available units without replacement. Include a feasible renewal and the suburban option as applicable.", BLUE)
    arrow(ax, [(6.90, 2.19), (7.50, 2.19)])
    arrow(ax, [(10.65, 2.70), (10.65, 3.03)])
    card(ax, .60, 3.03, 13.20, 1.14, "Value each option at its offered rent",
         "The budget is income including buyout installments, less rent and $300 in fixed expenses. Utility adds income-weighted housing quality and neighborhood attributes, local group ties and attachment, and accounts for commute, moving cost and suburban affinity.", GREEN, size=12)
    ax.plot([7.20, 7.20], [4.17, 4.39], color=LINE, lw=1.25)
    ax.plot([3.75, 10.65], [4.39, 4.39], color=LINE, lw=1.25)
    for x in [3.75, 10.65]:
        arrow(ax, [(x, 4.39), (x, 4.62)])
    card(ax, .60, 4.62, 6.30, 1.53, "Ordinary choice   /   36-month forecast",
         "Compare staying at the renewal offer with the best feasible city or suburban alternative. An entrant compares the best visible city apartment with remaining in the suburbs. Move only for a utility improvement.", GREEN, size=11.9)
    card(ax, 7.50, 4.62, 6.30, 1.53, "Positive buyout offer   /   240-month forecast",
         "First test the ordinary choice with zero payment. If the tenant would leave anyway, use that outcome. Otherwise try the owner’s maximum on the best destination and solve for the least compensation the tenant would accept there.", GOLD, size=11.9)
    for x in [3.75, 10.65]:
        arrow(ax, [(x, 6.15), (x, 6.50)])
    card(ax, .60, 6.50, 6.30, 1.63, "Record the ordinary outcome",
         "Stay or renew, sign a city lease, or leave for the suburbs. A forced resident with no feasible city choice or affordable suburbs is recorded as priced out. An unsuccessful new applicant is recorded as entry rejected.", GREY, size=12)
    card(ax, 7.50, 6.50, 6.30, 1.63, "Settle the bargain or return to ordinary choice",
         "Split the difference between the tenant minimum and owner maximum 50/50. Recheck funding and improvement. A completed deal transfers the lump sum and models tenant income as a 20-year annuity. A failed deal goes back to the zero-payment comparison.", GREY, size=11.8)
    return fig


def policy_accounts():
    fig, ax = sheet("From policy rules to measured welfare",
                    "Policy changes the offers households receive. The welfare report reads the realized monthly records after the simulation.",
                    4, "Code: FOUR_POLICY_SHARES  •  policies/stabilized.py and buyout_reset.py  •  welfare.save_welfare  •  seed_comparison.save_window_tables")
    section(ax, .60, 1.60, "Four policy settings")
    policy_rows = [
        ("Free market", "0% of units regulated. Ordinary pricing and renewal rules apply."),
        ("50% perpetual stabilization", "Half the units carry the cap across tenancies. Buyouts are disabled."),
        ("100% stabilization with buyouts", "The cap protects the incumbent. A vacancy permits a rent reset. Owners can offer buyouts at expiry."),
        ("100% perpetual stabilization", "All units carry the cap across tenancies. Buyouts are disabled."),
    ]
    for i, (title, body) in enumerate(policy_rows):
        card(ax, .60, 1.99 + i * 1.40, 4.28, 1.22, title, body, BLUE, size=11.5, heading=13)
    ax.text(.62, 7.69, "Baseline stabilized annual increase: 0%.", va="top", size=11, color=MUTED)
    x, w = 5.40, 8.40
    card(ax, x, 1.73, w, 1.00, "Read the monthly household and landlord ledgers",
         "Use realized rents, occupancy, costs, household utilities and completed transfers for each policy.", GREY, size=11.7, heading=13.6)
    ax.plot([9.60, 9.60], [2.73, 2.98], color=LINE, lw=1.25)
    ax.plot([7.41, 11.78], [2.98, 2.98], color=LINE, lw=1.25)
    for center in [7.41, 11.78]:
        arrow(ax, [(center, 2.98), (center, 3.23)])
    card(ax, x, 3.23, 4.03, 2.58, "Consumer surplus",
         "For each resident-month, find the city rent at which the household would be indifferent to the suburbs. If suburban rent is unaffordable, use the city affordability ceiling. Subtract actual rent and add completed buyout lump sums to recipients.", GREEN, size=12)
    card(ax, 9.77, 3.23, 4.03, 2.58, "Producer surplus",
         "Sum rents collected minus renovation spending and buyout lump sums paid. The separate landlord cash-profit account also deducts operating costs (including the rent-based assessment) and turnover fees.", GOLD, size=12)
    ax.plot([7.41, 7.41, 11.78, 11.78], [5.81, 6.05, 6.05, 5.81], color=LINE, lw=1.25)
    arrow(ax, [(9.60, 6.05), (9.60, 6.35)])
    card(ax, x, 6.35, w, 1.66, "Total social surplus = consumer surplus + producer surplus",
         "Add the two monthly accounts. Buyout cash transfers appear once on each side with opposite signs. For the final 120-month comparison, sum months 241–360 within each run, then average the two seed totals for each policy and immigration rate.", PURPLE, size=12.2)
    return fig


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pages = [("monthly-clock", monthly_clock), ("landlord-decisions", owner_decisions),
             ("household-choices", household_choices), ("policy-and-welfare", policy_accounts)]
    with PdfPages(OUT / "rental-market-model.pdf", metadata={"Title": "The rental housing agent-based model"}) as pdf:
        for name, draw in pages:
            fig = draw()
            pdf.savefig(fig)
            fig.savefig(OUT / f"{name}.png", dpi=150)
            plt.close(fig)


if __name__ == "__main__":
    main()
