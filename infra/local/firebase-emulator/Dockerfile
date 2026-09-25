# Firebase Authentication emulator for local development only.
# Uses a "demo-" project ID, which the Firebase CLI treats as fully offline: no real
# Firebase project, no credentials, no network calls to Google.
FROM node:22.23.3-alpine
RUN npm install --global --no-fund --no-audit firebase-tools@15.31.0
WORKDIR /emulator
COPY firebase.json ./
RUN chown -R node:node /emulator
USER node
EXPOSE 9099
CMD ["firebase", "emulators:start", "--only", "auth", "--project", "demo-strading"]
