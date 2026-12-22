/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Management protection and independently allocated IGTK slots.
 */
#include <sys/param.h>
#include <sys/systm.h>
#include <sys/kernel.h>
#include <sys/endian.h>
#include <sys/malloc.h>
#include <sys/mbuf.h>
#include <sys/socket.h>

#include <net/if.h>
#include <net/if_media.h>
#include <net/ethernet.h>
#include <net80211/ieee80211_var.h>

void
ieee80211_pmf_vattach(struct ieee80211vap *vap)
{
	mtx_init(&vap->iv_pmf.lock, "802.11 PMF", NULL, MTX_DEF);
}

void
ieee80211_pmf_reset(struct ieee80211vap *vap)
{
	struct ieee80211_pmf_state *pmf = &vap->iv_pmf;

	mtx_lock(&pmf->lock);
	explicit_bzero(pmf->igtk, sizeof(pmf->igtk));
	if (vap->iv_opmode == IEEE80211_M_HOSTAP)
		pmf->ap.tx_keyid = 0;
	else
		memset(pmf->peer, 0, sizeof(pmf->peer));
	pmf->negotiated = false;
	mtx_unlock(&pmf->lock);
}

void
ieee80211_pmf_vdetach(struct ieee80211vap *vap)
{
	ieee80211_pmf_reset(vap);
	mtx_destroy(&vap->iv_pmf.lock);
}

bool
ieee80211_pmf_associate(struct ieee80211_node *ni)
{
	struct ieee80211vap *vap = ni->ni_vap;
	struct ieee80211_pmf_state *pmf = &vap->iv_pmf;
	struct ieee80211_pmf_rsn local = {0}, peer = {0};
	const uint8_t *ie;
	bool negotiated;

	/* The RSN IEs belong to the current association. Their capabilities
	 * decide whether robust management protection was negotiated. */
	IEEE80211_LOCK(ni->ni_ic);
	ie = vap->iv_rsn_ie;
	if (ie != NULL && !ieee80211_pmf_parse_rsn(ie, ie[1] + 2, &local)) {
		IEEE80211_UNLOCK(ni->ni_ic);
		return (false);
	}
	ie = ni->ni_ies.rsn_ie;
	if (ie != NULL && !ieee80211_pmf_parse_rsn(ie, ie[1] + 2, &peer) &&
	    (local.caps & RSN_CAP_MFP_CAPABLE) != 0) {
		IEEE80211_UNLOCK(ni->ni_ic);
		return (false);
	}
	IEEE80211_UNLOCK(ni->ni_ic);
	if (!ieee80211_pmf_negotiate(&local, &peer,
	    IEEE80211_IS_CHAN_6GHZ(ni->ni_chan), &negotiated))
		return (false);

	mtx_lock(&pmf->lock);
	explicit_bzero(pmf->igtk, sizeof(pmf->igtk));
	IEEE80211_ADDR_COPY(pmf->peer, ni->ni_bssid);
	pmf->negotiated = negotiated;
	mtx_unlock(&pmf->lock);
	return (true);
}

/* The beacon RSN IE changes under the com lock. Keep the group transmit
 * policy under the PMF lock so the transmit path never has to take it. */
void
ieee80211_pmf_ap_config(struct ieee80211vap *vap)
{
	struct ieee80211_pmf_state *pmf = &vap->iv_pmf;
	struct ieee80211_pmf_rsn ap = {0};
	const uint8_t *ie = vap->iv_rsn_ie;

	IEEE80211_LOCK_ASSERT(vap->iv_ic);
	if (ie != NULL && !ieee80211_pmf_parse_rsn(ie, ie[1] + 2, &ap))
		ap.group_management_cipher = 0xff; /* fail closed */
	vap->iv_sae_auth = (ap.akm_mask & (1U << (RSN_ASE_SAE_UNSPEC - 1))) != 0 &&
	    (ap.caps & RSN_CAP_MFP_CAPABLE) != 0;
	if (++vap->iv_sae_generation == 0)
		vap->iv_sae_generation++;
	mtx_lock(&pmf->lock);
	if (pmf->ap.cipher != ap.group_management_cipher) {
		explicit_bzero(pmf->igtk, sizeof(pmf->igtk));
		pmf->ap.tx_keyid = 0;
		pmf->ap.cipher = ap.group_management_cipher;
	}
	mtx_unlock(&pmf->lock);
}

bool
ieee80211_pmf_ap_accept(struct ieee80211_node *ni, const uint8_t *rsn,
    bool *enabled, bool *owe)
{
	struct ieee80211vap *vap = ni->ni_vap;
	struct ieee80211_pmf_state *pmf = &vap->iv_pmf;
	struct ieee80211_pmf_rsn ap = {0}, sta = {0};
	const uint8_t *ie;
	bool valid;

	if (rsn != NULL && !ieee80211_pmf_parse_rsn(rsn, rsn[1] + 2, &sta))
		return (false);
	IEEE80211_LOCK(vap->iv_ic);
	ie = vap->iv_rsn_ie;
	valid = (ie == NULL || ieee80211_pmf_parse_rsn(ie, ie[1] + 2, &ap)) &&
	    ieee80211_pmf_negotiate(&sta, &ap,
	    IEEE80211_IS_CHAN_6GHZ(ni->ni_chan), enabled);
	if (valid && ((sta.akm_mask & (1U << (RSN_ASE_SAE_UNSPEC - 1))) != 0 ||
	    (ni->ni_flags & IEEE80211_NODE_SAE) != 0))
		valid = *enabled && vap->iv_sae_auth &&
		    (ni->ni_flags & IEEE80211_NODE_SAE) != 0 &&
		    sta.akm_mask == (1U << (RSN_ASE_SAE_UNSPEC - 1));
	*owe = (sta.akm_mask & (1U << (RSN_ASE_OWE - 1))) != 0;
	if (valid && (*owe || ap.akm_mask == (1U << (RSN_ASE_OWE - 1))))
		valid = *enabled && sta.akm_mask == (1U << (RSN_ASE_OWE - 1)) &&
		    (ap.akm_mask & sta.akm_mask) != 0;
	if (valid && *enabled) {
		mtx_lock(&pmf->lock);
		valid = pmf->ap.cipher == ap.group_management_cipher &&
		    pmf->ap.tx_keyid != 0;
		mtx_unlock(&pmf->lock);
	}
	IEEE80211_UNLOCK(vap->iv_ic);
	return (valid);
}

int
ieee80211_pmf_sa_query_send(struct ieee80211_node *ni, bool response, uint16_t id)
{
	struct ieee80211_bpf_params params = {0};
	struct mbuf *m;
	uint8_t *frm;

	m = ieee80211_getmgtframe(&frm, ni->ni_ic->ic_headroom +
	    sizeof(struct ieee80211_frame), 4);
	if (m == NULL)
		return (ENOMEM);
	frm[0] = IEEE80211_ACTION_CAT_SA_QUERY;
	frm[1] = response ? 1 : 0;
	le16enc(frm + 2, id);
	m->m_len = m->m_pkthdr.len = 4;
	params.ibp_flags = IEEE80211_BPF_CRYPTO;
	params.ibp_pri = WME_AC_VO;
	params.ibp_rate0 = ni->ni_txparms->mgmtrate;
	params.ibp_try0 = ni->ni_txparms->maxretry;
	params.ibp_power = ni->ni_txpower;
	ieee80211_ref_node(ni);
	return (ieee80211_mgmt_output(ni, m, IEEE80211_FC0_SUBTYPE_ACTION,
	    &params));
}

bool
ieee80211_pmf_active(struct ieee80211_node *ni)
{
	struct ieee80211vap *vap = ni->ni_vap;
	struct ieee80211_pmf_state *pmf = &vap->iv_pmf;
	bool active;

	if (IEEE80211_KEY_UNDEFINED(&ni->ni_ucastkey) ||
	    (ni->ni_ucastkey.wk_flags & IEEE80211_KEY_NOREPLAY) != 0)
		return (false);
	switch (ni->ni_ucastkey.wk_cipher->ic_cipher) {
	case IEEE80211_CIPHER_AES_CCM:
	case IEEE80211_CIPHER_AES_CCM_256:
	case IEEE80211_CIPHER_AES_GCM_128:
	case IEEE80211_CIPHER_AES_GCM_256:
		break;
	default:
		return (false);
	}
	if (vap->iv_opmode == IEEE80211_M_HOSTAP)
		return ((ni->ni_flags & IEEE80211_NODE_PMF) != 0);
	if (vap->iv_opmode != IEEE80211_M_STA)
		return (false);
	mtx_lock(&pmf->lock);
	active = pmf->negotiated && IEEE80211_ADDR_EQ(pmf->peer, ni->ni_bssid);
	mtx_unlock(&pmf->lock);
	return (active);
}

bool
ieee80211_pmf_robust_mbuf(struct mbuf *m)
{
	uint8_t header[25];
	size_t len;

	len = MIN(m->m_pkthdr.len, sizeof(header));
	m_copydata(m, 0, len, header);
	return (ieee80211_pmf_robust(header, len));
}

static const uint8_t bip_ciphers[] = {
	[IEEE80211_CIPHER_BIP_CMAC_128] = RSN_CSE_BIP_CMAC_128,
	[IEEE80211_CIPHER_BIP_CMAC_256] = RSN_CSE_BIP_CMAC_256,
	[IEEE80211_CIPHER_BIP_GMAC_128] = RSN_CSE_BIP_GMAC_128,
	[IEEE80211_CIPHER_BIP_GMAC_256] = RSN_CSE_BIP_GMAC_256,
};

int
ieee80211_pmf_setkey(struct ieee80211vap *vap, const struct ieee80211req_key *ik)
{
	struct ieee80211_pmf_state *pmf = &vap->iv_pmf;
	struct ieee80211_pmf_rsn local;
	struct ieee80211_bip_key *key;
	const uint8_t *ie;
	uint8_t cipher;
	size_t len;
	bool hostap = vap->iv_opmode == IEEE80211_M_HOSTAP;
	bool valid = false;

	if ((!hostap && vap->iv_opmode != IEEE80211_M_STA) ||
	    ik->ik_keyix < IEEE80211_IGTK_FIRST ||
	    ik->ik_keyix >= IEEE80211_IGTK_FIRST + IEEE80211_IGTK_COUNT ||
	    (ik->ik_flags & (IEEE80211_KEY_RECV | IEEE80211_KEY_GROUP)) !=
	    (IEEE80211_KEY_RECV | IEEE80211_KEY_GROUP) ||
	    (ik->ik_flags & IEEE80211_KEY_NOREPLAY) != 0 ||
	    (ik->ik_flags & (IEEE80211_KEY_XMIT | IEEE80211_KEY_DEFAULT)) !=
	    (hostap ? IEEE80211_KEY_XMIT | IEEE80211_KEY_DEFAULT : 0) ||
	    !IEEE80211_IS_MULTICAST(ik->ik_macaddr))
		return (EINVAL);
	cipher = ik->ik_type < nitems(bip_ciphers) ? bip_ciphers[ik->ik_type] : 0;
	len = ieee80211_bip_keylen(cipher);
	if (len == 0 || ik->ik_keylen != len || ik->ik_keyrsc > IEEE80211_BIP_IPN_MAX)
		return (EINVAL);
	IEEE80211_LOCK(vap->iv_ic);
	ie = vap->iv_rsn_ie;
	if (ie != NULL && ieee80211_pmf_parse_rsn(ie, ie[1] + 2, &local) &&
	    local.group_management_cipher == cipher &&
	    (local.caps & RSN_CAP_MFP_CAPABLE) != 0) {
		mtx_lock(&pmf->lock);
		if (hostap ? pmf->ap.cipher == cipher :
		    pmf->negotiated && IEEE80211_ADDR_EQ(pmf->peer,
		    vap->iv_bss->ni_bssid)) {
			key = &pmf->igtk[ik->ik_keyix - IEEE80211_IGTK_FIRST];
			valid = ieee80211_bip_install_cipher(key, cipher,
			    ik->ik_keydata, len, ik->ik_keyrsc);
			if (hostap && valid)
				pmf->ap.tx_keyid = ik->ik_keyix;
		}
		mtx_unlock(&pmf->lock);
	}
	IEEE80211_UNLOCK(vap->iv_ic);
	return (valid ? 0 : EINVAL);
}

int
ieee80211_pmf_getkey(struct ieee80211vap *vap, struct ieee80211req_key *ik, bool privileged)
{
	struct ieee80211_pmf_state *pmf = &vap->iv_pmf;
	struct ieee80211_bip_key *key;
	int error = 0;

	if (ik->ik_keyix < IEEE80211_IGTK_FIRST ||
	    ik->ik_keyix >= IEEE80211_IGTK_FIRST + IEEE80211_IGTK_COUNT)
		return (EINVAL);
	mtx_lock(&pmf->lock);
	key = &pmf->igtk[ik->ik_keyix - IEEE80211_IGTK_FIRST];
	if (key->keylen == 0) {
		error = ENOENT;
	} else {
		for (unsigned int i = 0; i < nitems(bip_ciphers); i++) {
			if (bip_ciphers[i] == key->cipher) {
				ik->ik_type = i;
				break;
			}
		}
		ik->ik_flags = IEEE80211_KEY_RECV | IEEE80211_KEY_GROUP;
		if (vap->iv_opmode == IEEE80211_M_HOSTAP) {
			ik->ik_flags |= IEEE80211_KEY_XMIT;
			if (ik->ik_keyix == pmf->ap.tx_keyid)
				ik->ik_flags |= IEEE80211_KEY_DEFAULT;
		}
		ik->ik_keylen = key->keylen;
		memset(ik->ik_macaddr, 0xff, IEEE80211_ADDR_LEN);
		ik->ik_keytsc = ik->ik_keyrsc = 0;
		explicit_bzero(ik->ik_keydata, sizeof(ik->ik_keydata));
		if (privileged) {
			if (vap->iv_opmode == IEEE80211_M_HOSTAP)
				ik->ik_keytsc = key->tx_ipn;
			else
				ik->ik_keyrsc = key->rx_ipn;
			memcpy(ik->ik_keydata, key->key, key->keylen);
		}
	}
	mtx_unlock(&pmf->lock);
	return (error);
}

int
ieee80211_pmf_delkey(struct ieee80211vap *vap, uint16_t id)
{
	struct ieee80211_pmf_state *pmf = &vap->iv_pmf;

	if (id < IEEE80211_IGTK_FIRST || id >= IEEE80211_IGTK_FIRST + IEEE80211_IGTK_COUNT)
		return (EINVAL);
	mtx_lock(&pmf->lock);
	if (vap->iv_opmode == IEEE80211_M_HOSTAP && pmf->ap.tx_keyid == id)
		pmf->ap.tx_keyid = 0;
	explicit_bzero(&pmf->igtk[id - IEEE80211_IGTK_FIRST], sizeof(pmf->igtk[0]));
	mtx_unlock(&pmf->lock);
	return (0);
}

bool
ieee80211_pmf_group_rx(struct ieee80211_node *ni, struct mbuf *m)
{
	struct ieee80211_pmf_state *pmf = &ni->ni_vap->iv_pmf;
	struct ieee80211_bip_key *key;
	struct ieee80211_frame *wh;
	uint8_t *frame;
	size_t len = m->m_pkthdr.len, trim = 0;

	if (len < sizeof(*wh) + IEEE80211_BIP_MMIE_128 + 2 ||
	    len > IEEE80211_MAX_LEN + IEEE80211_BIP_MMIE_256)
		return (false);
	frame = malloc(len, M_80211_CRYPTO, M_NOWAIT);
	if (frame == NULL)
		return (false);
	m_copydata(m, 0, len, frame);
	wh = (struct ieee80211_frame *)frame;
	mtx_lock(&pmf->lock);
	if (pmf->negotiated && IEEE80211_ADDR_EQ(pmf->peer, wh->i_addr2) &&
	    IEEE80211_ADDR_EQ(pmf->peer, wh->i_addr3)) {
		for (unsigned int i = 0; i < IEEE80211_IGTK_COUNT; i++) {
			key = &pmf->igtk[i];
			if (ieee80211_bip_verify(key, IEEE80211_IGTK_FIRST + i, frame, len)) {
				trim = ieee80211_bip_mmie_len(key->cipher);
				break;
			}
		}
	}
	mtx_unlock(&pmf->lock);
	free(frame, M_80211_CRYPTO);
	if (trim != 0)
		m_adj(m, -(int)trim);
	return (trim != 0);
}

/* Called with the transmit lock after the addresses and subtype are final. */
int
ieee80211_pmf_group_tx(struct ieee80211vap *vap, struct mbuf *m)
{
	struct ieee80211_pmf_state *pmf = &vap->iv_pmf;
	struct ieee80211_bip_key *key;
	size_t len = m->m_pkthdr.len, total = len;
	uint8_t *frame, id;
	int error = EACCES;

	mtx_lock(&pmf->lock);
	if (pmf->ap.cipher == 0) {
		mtx_unlock(&pmf->lock);
		return (0);
	}
	id = pmf->ap.tx_keyid;
	if (id == 0 || len > IEEE80211_MAX_LEN)
		goto out;
	key = &pmf->igtk[id - IEEE80211_IGTK_FIRST];
	if (key->tx_ipn == IEEE80211_BIP_IPN_MAX) {
		error = EOVERFLOW;
		goto out;
	}
	frame = malloc(len + IEEE80211_BIP_MMIE_256, M_80211_CRYPTO, M_NOWAIT);
	if (frame == NULL) {
		error = ENOMEM;
		goto out;
	}
	m_copydata(m, 0, len, frame);
	if (ieee80211_bip_sign_cipher(key->cipher, key->key, key->keylen,
	    id, ++key->tx_ipn, frame, &total, len + IEEE80211_BIP_MMIE_256))
		error = m_append(m, total - len, frame + len) ? 0 : ENOMEM;
	free(frame, M_80211_CRYPTO);
out:
	mtx_unlock(&pmf->lock);
	return (error);
}
