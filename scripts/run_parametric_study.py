"""Run the three-policy immigration and information welfare response-surface study."""
from run_policy_sweep import main as run_sweep


def main():
    run_sweep(response_surface=True)


if __name__ == "__main__":
    main()
