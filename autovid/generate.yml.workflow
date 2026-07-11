name: Generate AutoVid videos

on:
  schedule:
    # Runs once a day at 13:00 UTC. Adjust as you like.
    - cron: "0 13 * * *"
  workflow_dispatch:
    inputs:
      topic:
        description: "Broad topic to generate videos about"
        required: false
        default: "economics"
      count:
        description: "How many videos to generate"
        required: false
        default: "3"

jobs:
  generate:
    runs-on: ubuntu-latest
    timeout-minutes: 60

    steps:
      - name: Checkout repo
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          # 3.10: the RVC voice stack (fairseq) doesn't run on 3.11+.
          python-version: "3.10"

      - name: Install ffmpeg
        run: |
          sudo apt-get update
          sudo apt-get install -y ffmpeg

      - name: Install Python dependencies
        run: |
          pip install -r requirements.txt

      - name: Run smoke test
        env:
          OPENROUTER_API_KEY: ${{ secrets.OPENROUTER_API_KEY }}
        run: |
          python test_pipeline.py

      - name: Generate videos
        env:
          OPENROUTER_API_KEY: ${{ secrets.OPENROUTER_API_KEY }}
        run: |
          python main.py \
            --topic "${{ github.event.inputs.topic || 'economics' }}" \
            --count "${{ github.event.inputs.count || '3' }}"

      - name: Upload generated videos
        uses: actions/upload-artifact@v4
        with:
          name: autovid-output-${{ github.run_number }}
          path: output/
          if-no-files-found: warn

      - name: Upload logs
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: autovid-logs-${{ github.run_number }}
          path: logs/
          if-no-files-found: ignore
