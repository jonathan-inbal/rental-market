"""Run the 30-condition buyout study through the standard policy sweep."""
from run_policy_sweep import main as run_sweep


# Each setting can also be overridden from the command line. The standard
# comparison resolver supplies the city, coverage, seed and model rules.
DEFAULTS = {
    "scenarios": ["buyout_reset"],
    "immigration_rates": [.03, .05, .07, .09, .11, .13],
    "information_scores": [.2, .4, .6, .8, 1.],
}


def main():
    run_sweep(single_surface=DEFAULTS)


if __name__ == "__main__":
    main()
