# Setup with real YouTube and Cloudflare R2

You do this once. The keys are private: write them only in the file `.env` on your own computer.

## 1. Prepare the file

Copy `.env.example` and name the copy `.env`.

## 2. Google keys for YouTube

1. Open https://console.cloud.google.com and create a project.
2. In **APIs & Services > Library**, find **YouTube Data API v3** and press **Enable**.
3. Open **Google Auth Platform** (OAuth consent screen). Enter an app name and your e-mail address, and choose **External**.
4. Under **Audience**, add the Google account of your YouTube channel as a **test user**.
5. Under **Clients**, create a client of the type **Web application**. Add this authorised redirect URI exactly:

       http://localhost:5000/oauth/callback

6. Copy the client ID and client secret into `.env`.

While the Google app is in **Testing**, Google ends the permission after 7 days. The website then shows "connect again".
Change the publishing status to **In production** to avoid this. Google may show a warning until it has verified the app.

## 3. Cloudflare R2 keys

1. Create an account at https://dash.cloudflare.com and open **R2**. Cloudflare may ask for a payment method, even for the free amount.
2. Create a bucket, for example `product-videos`. Keep it private.
3. Open **Manage API tokens** and create a token with **Object Read & Write** for this bucket.
4. Copy the account ID, access key ID, secret access key and bucket name into `.env`.

The free amount is 10 GB of storage a month.

## 4. Start

    pip install -r requirements.txt
    python run.py

Open http://localhost:5000, create an account and press **YouTube > Connect a YouTube channel**.
Try your first video with the visibility **private**.

## 5. Keep it running

The scheduler works only while the program runs. Use a computer that stays on, or a server.
With Docker:

    docker build -t video-scheduler .
    docker run -d --restart unless-stopped --env-file .env -p 5000:5000 -v scheduler:/data video-scheduler

For a public address, use HTTPS in front of the program, change `BASE_URL` in `.env`,
and add the new address with `/oauth/callback` to the Google client. Keep the folder `data/`: it holds the database and the secret keys.
