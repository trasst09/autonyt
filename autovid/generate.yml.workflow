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
          python-version: "3.11"

      - name: Install ffmpeg
        run: |
          sudo apt-get update
          sudo apt-get install -y ffmpeg

      - name: Install Python dependencies
        run: |
          pip install -r requirements.txt

      - name: Download Piper voice model
        run: |
          mkdir -p voices
          curl -L -o voices/en_US-lessac-medium.onnx \
            https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx
          curl -L -o voices/en_US-lessac-medium.onnx.json \
            https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json

      - name: Run smoke test
        run: |
          python test_pipeline.py

      - name: Generate videos
        env:
          NEMOTRON_API_KEY: ${{ secrets.NEMOTRON_API_KEY }}
          NEMOTRON_BASE_URL: ${{ secrets.NEMOTRON_BASE_URL }}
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
